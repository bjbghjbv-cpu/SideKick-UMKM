import 'dart:async';

import 'package:flutter/widgets.dart';

import 'analysis.dart';
import 'api.dart';
import 'app_state.dart';
import 'models.dart';
import 'quota.dart';

final _uuidRe = RegExp(r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}');

/// Text for the owner never carries an ID or a JSON fragment (the backend cleans it too; this is the second guard).
String plainText(String s) {
  var t = s.replaceAll(_uuidRe, '');
  final obj = RegExp(r'\{[^{}]*\}');
  while (obj.hasMatch(t)) {
    t = t.replaceAll(obj, '');
  }
  t = t.replaceAll(RegExp(r'\[[^\[\]]*["{][^\[\]]*\]'), '').replaceAll(RegExp(r'"\w+"\s*:\s*[^\s,;]+'), '');
  return t.replaceAll(RegExp(r'\s+([.,;:?!])'), r'\1').replaceAll(RegExp(r'[ \t]{2,}'), ' ').trim();
}

const readinessLevels = ['Revisi Dulu', 'Siap Uji Pasar Terbatas', 'Siap Diluncurkan'];

/// What 02.5 shows for the recommendation chain of one version. Derived only from server state.
enum RecView { loading, analysisRequired, personal, none, running, published, held, needsData, failed, notConfigured }

/// F06/F07/F13 state of one product version: readiness, recommendation chain, owner criteria, real tests,
/// decisions. Cached in AppState so leaving and returning never restarts a run or replays the success.
class ReviewCtl extends ChangeNotifier implements Closable {
  ReviewCtl(this.app, this.productId, this.versionNo, {this.pollEvery = const Duration(seconds: 2)});
  final AppState app;
  final String productId;
  final int versionNo;
  Duration pollEvery;

  Json? analysis, rec, readiness, plan;
  String? versionName;
  List<Json> history = [], tests = [], criteria = [], decisions = [];
  bool loaded = false, starting = false, saving = false;
  String? loadError, actionError;
  bool celebrating = false;
  String _key = newIdempotencyKey();
  Timer? _poll, _celebrate;
  int _attached = 0;
  bool _closed = false, _polling = false;

  String get _biz => '/businesses/${app.business!.id}';
  String get _ver => '$_biz/products/$productId/versions/$versionNo';
  String get idempotencyKey => _key;
  bool get isDemo => app.business?.isDemo ?? false;

  String? get runStatus => rec?['status'] as String?;
  bool get running => starting || runStatus == 'berjalan' || runStatus == 'menunggu_pemilik';
  String get status => (readiness?['status'] as String?) ?? readinessLevels.first;
  List<String> _strings(String k) => [for (final x in (readiness?[k] as List? ?? const [])) '$x'];
  List<String> get missing => _strings('missing');

  /// 1-3 proposed next steps from the stored evidence of this version (works with no recommendation).
  List<Json> get steps => [for (final x in (plan?['steps'] as List? ?? const [])) x as Json];
  List<String> get reasons => _strings('reasons');

  /// The published chain to show: the run itself, else the latest earlier published one (kept visible
  /// when a newer attempt failed or is held).
  Json? get published {
    if (runStatus == 'diterbitkan') return rec;
    final p = rec?['latest_published'];
    return p is Map ? p as Json : null;
  }

  bool get publishedIsOlder => published != null && runStatus != 'diterbitkan';

  Json? get publishedRec {
    final p = published;
    if (p == null) return null;
    for (final r in (p['recommendations'] as List)) {
      if ((r as Map)['stage'] == 'diterbitkan') return r as Json;
    }
    return null;
  }

  List<Json> get reviews => [for (final r in (rec?['reviews'] as List? ?? const [])) r as Json];
  List<Json> get publishedReviews => [for (final r in (published?['reviews'] as List? ?? const [])) r as Json];

  RecView get view {
    if (!loaded) return RecView.loading;
    if (rec != null) {
      return switch (runStatus) {
        'berjalan' || 'menunggu_pemilik' => RecView.running,
        'diterbitkan' => RecView.published,
        'ditahan' => RecView.held,
        'perlu_data' => RecView.needsData,
        _ => rec!['provider'] == null ? RecView.notConfigured : RecView.failed,
      };
    }
    final a = analysis;
    if (a == null || !const {'selesai', 'sebagian'}.contains(a['status'])) return RecView.analysisRequired;
    if (a['mode'] == 'personal') return RecView.personal;
    return RecView.none;
  }

  /// idle / thinking / success / needsEvidence. A completed run that still needs evidence keeps needsEvidence.
  String get mascot {
    if (running) return 'thinking';
    if (celebrating) return 'success';
    final v = view;
    if (v == RecView.published) return status == readinessLevels.last && missing.isEmpty ? 'idle' : 'needsEvidence';
    if (v == RecView.loading || v == RecView.none) return 'idle';
    return 'needsEvidence';
  }

  /// Real stages stored by the chain so far (draft, each Critic check, the revision, publication).
  List<String> get stages {
    final has = {for (final r in (rec?['recommendations'] as List? ?? const [])) (r as Map)['stage']};
    return [if (has.contains('draf')) 'Draf Reporting Agent selesai', for (final r in reviews) 'Pemeriksaan Critic ke-${r['attempt']} ${r['status'] == 'gagal' ? 'gagal' : 'selesai'}', if (has.contains('revisi')) 'Revisi Reporting Agent selesai', if (has.contains('diterbitkan')) 'Rekomendasi diterbitkan'];
  }

  @override
  void notifyListeners() {
    if (!_closed) super.notifyListeners();
  }

  void attach() {
    _attached++;
    load();
  }

  void detach() {
    if (_attached > 0) _attached--;
    if (_attached == 0) _poll?.cancel();
  }

  @override
  void close() {
    _closed = true;
    _poll?.cancel();
    _celebrate?.cancel();
  }

  Future<Json?> _opt(String path) async {
    try {
      return await app.api.get(path) as Json;
    } on ApiException catch (e) {
      if (e.code == 'no_run' || e.status == 404) return null;
      rethrow;
    }
  }

  Future<void> load() async {
    loadError = null;
    try {
      if (versionName == null) {
        try {
          final j = await app.api.get('$_biz/products/$productId/versions') as Json;
          for (final v in (j['versions'] as List)) {
            if (v['version_no'] == versionNo) versionName = v['name'] as String?;
          }
        } on ApiException {
          // cosmetic only
        }
      }
      analysis = await _opt('$_ver/analysis-run');
      rec = await _opt('$_ver/recommendation-run');
      await _refreshFacts();
      loaded = true;
    } on NetworkFailure {
      loadError = 'Tidak dapat terhubung ke server. Hasil terakhir tetap ditampilkan; coba lagi.';
    } on ApiException catch (e) {
      loadError = e.message;
    }
    notifyListeners();
    _ensurePolling();
  }

  Future<void> _refreshFacts() async {
    readiness = await app.api.get('$_ver/readiness') as Json;
    plan = await _opt('$_ver/action-plan');
    history = [for (final h in ((await app.api.get('$_ver/readiness/history')) as Json)['assessments'] as List) h as Json];
    criteria = [for (final h in ((await app.api.get('$_ver/criteria')) as Json)['criteria'] as List) h as Json];
    tests = [for (final h in ((await app.api.get('$_ver/real-tests')) as Json)['tests'] as List) h as Json];
    decisions = [for (final h in ((await app.api.get('$_ver/decisions')) as Json)['decisions'] as List) h as Json];
  }

  void _ensurePolling() {
    if (_closed || _attached == 0 || !running || (_poll?.isActive ?? false)) return;
    _poll = Timer.periodic(pollEvery, (_) => _tick());
  }

  Future<void> _tick() async {
    if (_polling || _closed) return;
    _polling = true;
    try {
      final was = running;
      rec = await _opt('$_ver/recommendation-run');
      if (!running) {
        _poll?.cancel();
        await _refreshFacts();
        if (was && runStatus == 'diterbitkan') {
          celebrating = true;
          _celebrate?.cancel();
          _celebrate = Timer(const Duration(milliseconds: 3200), () {
            celebrating = false;
            notifyListeners();
          });
        }
      }
      loadError = null;
    } on NetworkFailure {
      // a missed poll is not a failure
    } on ApiException catch (e) {
      loadError = e.message;
    } finally {
      _polling = false;
    }
    notifyListeners();
  }

  /// Starts (or retries) the chain. A definitive failure renews the key: the server replays the old
  /// result for the same key, so a retry with it would just return the failure again.
  Future<void> start() async {
    if (starting) return;
    starting = true;
    actionError = null;
    notifyListeners();
    try {
      final r = await app.api.post('$_ver/recommendations', body: {}, headers: {'Idempotency-Key': _key}) as Json;
      rec = await _opt('$_ver/recommendation-run') ?? r;
      if (const {'gagal', 'ditahan', 'perlu_data'}.contains(r['status'])) _key = newIdempotencyKey();
    } on NetworkFailure {
      actionError = 'Tidak dapat terhubung ke server. Coba lagi; permintaan tidak akan terkirim dua kali.';
    } on ApiException catch (e) {
      actionError = e.message;
      _key = newIdempotencyKey();
      if (e.code == 'analysis_required' || e.code == 'personal_mode') await load();
    }
    starting = false;
    if (!running) {
      try {
        await _refreshFacts();
      } catch (_) {}
    }
    notifyListeners();
    _ensurePolling();
  }

  /// A fresh start after held/failed/needs-data (new key, a new chain on the same stored facts).
  Future<void> retry() {
    _key = newIdempotencyKey();
    return start();
  }

  /// Returns per-field errors (empty = saved).
  Future<Map<String, String>> addCriteria({required int minParticipants, required double sharePercent, String? note}) async {
    return _write('$_ver/criteria', {'min_participants': minParticipants, 'min_interested_share': (sharePercent / 100).toStringAsFixed(3), if (note != null && note.trim().isNotEmpty) 'note': note.trim()}, const {'min_interested_share': 'sharePercent', 'min_participants': 'minParticipants'});
  }

  Future<Map<String, String>> addTest({required String date, required int participants, required int interested, String? notes}) {
    return _write('$_ver/real-tests', {'observed_on': date, 'participants': participants, 'interested': interested, 'origin': isDemo ? 'Data Demo' : 'Data Aktual', if (notes != null && notes.trim().isNotEmpty) 'notes': notes.trim()}, const {'observed_on': 'date', 'participants': 'participants', 'interested': 'interested'});
  }

  Future<Map<String, String>> _write(String path, Map<String, Object> body, Map<String, String> fieldMap) async {
    if (saving) return const {};
    saving = true;
    actionError = null;
    notifyListeners();
    Map<String, String> errs = {};
    try {
      await app.api.post(path, body: body);
      await _refreshFacts();
    } on NetworkFailure {
      errs = {'_': 'Tidak dapat terhubung ke server. Isianmu tetap di formulir; coba lagi.'};
    } on ApiException catch (e) {
      errs = e.fieldErrors.isEmpty ? {'_': e.message} : {for (final f in e.fieldErrors.entries) (fieldMap[f.key] ?? '_'): f.value};
    }
    saving = false;
    notifyListeners();
    return errs;
  }

  /// Records the owner's decision. The status is NOT refreshed from it: a decision never changes status.
  final _decisionKeys = <String, String>{}; // one Idempotency-Key per pending decision: a retry after a lost reply replays, never duplicates

  Future<String?> addDecision(String action, String? note) async {
    if (saving) return null;
    saving = true;
    notifyListeners();
    String? err;
    final recId = (published ?? rec)?['rec_run_id'];
    final sig = '$action|${note?.trim() ?? ''}|$recId';
    final key = _decisionKeys.putIfAbsent(sig, newIdempotencyKey);
    try {
      await app.api.post(
        '$_ver/decisions',
        body: {
          'action': action,
          if (note != null && note.trim().isNotEmpty) 'note': note.trim(),
          // the recommendation the owner sees: the latest published one, which may be older than a failed attempt
          if ((published ?? rec) != null) 'rec_run_id': (published ?? rec)!['rec_run_id'],
        },
        headers: {'Idempotency-Key': key},
      );
      _decisionKeys.remove(sig);
      decisions = [for (final h in ((await app.api.get('$_ver/decisions')) as Json)['decisions'] as List) h as Json];
    } on NetworkFailure {
      err = 'Tidak dapat terhubung ke server. Keputusan belum tercatat.';
    } on ApiException catch (e) {
      err = e.message;
      if (e.status < 500) _decisionKeys.remove(sig); // a definitive refusal: the next try is a new request
    }
    saving = false;
    notifyListeners();
    return err;
  }
}

/// Chatbot Konsultasi Bisnis (F06) history of one version. Owns the draft text, so switching tabs keeps it.
class ConsultCtl extends ChangeNotifier implements Closable {
  ConsultCtl(this.app, this.productId, this.versionNo);
  final AppState app;
  final String productId;
  final int versionNo;
  final draft = TextEditingController();
  List<Json> messages = [];
  bool loaded = false, sending = false, loadFailed = false;
  String? error;
  bool _closed = false;
  String? _key, _keyText; // one Idempotency-Key per question text, kept until it succeeds (a repeat after a lost reply replays)

  String get _path => '/businesses/${app.business!.id}/products/$productId/versions/$versionNo/consultation';

  @override
  void notifyListeners() {
    if (!_closed) super.notifyListeners();
  }

  @override
  void close() => _closed = true;

  Future<void> load() async {
    if (loaded) return;
    loadFailed = false;
    try {
      final j = await app.api.get(_path) as Json;
      messages = [for (final m in (j['messages'] as List)) m as Json];
      loaded = true;
    } on NetworkFailure {
      loadFailed = true;
      error = 'Riwayat belum dapat dimuat. Periksa koneksi.';
    } on ApiException catch (e) {
      loadFailed = true;
      error = e.message;
    }
    notifyListeners();
  }

  bool get canSend => !sending && draft.text.trim().isNotEmpty && !(app.quota?.exhausted ?? false);

  Future<void> send() async {
    final text = draft.text.trim();
    if (sending || text.isEmpty || (app.quota?.exhausted ?? false)) return;
    sending = true;
    error = null;
    notifyListeners();
    try {
      if (_keyText != text) {
        _keyText = text;
        _key = newIdempotencyKey();
      }
      final j = await app.api.post('$_path/messages', body: {'message': text}, headers: {'Idempotency-Key': _key!}) as Json;
      _key = _keyText = null;
      final reply = {...(j['reply'] as Json)};
      messages = [
        ...messages,
        {...(j['user_message'] as Json), 'role': 'owner', 'content': text},
        reply,
      ];
      if (draft.text.trim() == text) draft.clear();
      if (j['quota'] is Map) app.setQuota(Quota.fromJson(j['quota'] as Json));
    } on NetworkFailure {
      error = 'Tidak dapat terhubung ke server. Pesanmu tetap di kolom; kirim lagi setelah koneksi pulih.';
    } on ApiException catch (e) {
      // 502: the answer could not be made. Short message; the text stays in the box and no quota was used (technical detail is in the server log).
      error = e.status == 502 ? 'Jawaban belum dapat dibuat. Pesanmu tetap di kolom dan kuota tidak terpakai; kirim lagi sebentar lagi.' : e.message;
      if (e.status == 429) {
        final reset = e.extra['reset_at'] as String?;
        final limit = (e.extra['limit'] as num?)?.toInt();
        if (reset != null) {
          app.setQuota(Quota(limit: limit, used: limit ?? 0, remaining: 0, resetAt: DateTime.parse(reset).toLocal()));
        }
      } else {
        app.refreshQuota();
      }
    }
    sending = false;
    notifyListeners();
  }
}

/// F07 retest comparison of two versions of one product. `played` remembers which changed cards already
/// animated, so returning from the evidence panel or rebuilding never replays them.
class CompareCtl extends ChangeNotifier implements Closable {
  CompareCtl(this.app, this.productId);
  final AppState app;
  final String productId;
  int? from, to;
  Json? data;
  bool loading = false;
  String? error;
  final Set<String> played = {};
  bool _closed = false;

  @override
  void notifyListeners() {
    if (!_closed) super.notifyListeners();
  }

  @override
  void close() => _closed = true;

  (int, int)? _pending;

  /// `force` refetches even when this pair is cached (opening the screen: v2 may have been re-analysed).
  /// A pair picked while another request is in flight is queued, never dropped.
  Future<void> load(int f, int t, {bool force = false}) async {
    if (loading) {
      _pending = (f, t);
      return;
    }
    if (!force && from == f && to == t && data != null) return;
    from = f;
    to = t;
    loading = true;
    error = null;
    notifyListeners();
    try {
      data = await app.api.get('/businesses/${app.business!.id}/products/$productId/compare', query: {'from_version': '$f', 'to_version': '$t'}) as Json;
    } on NetworkFailure {
      error = 'Tidak dapat terhubung ke server. Coba lagi.';
      data = null;
    } on ApiException catch (e) {
      error = e.message;
      data = null;
    }
    loading = false;
    notifyListeners();
    final next = _pending;
    _pending = null;
    if (next != null && !_closed) await load(next.$1, next.$2);
  }

  Future<void> reload() async {
    final f = from, t = to;
    data = null;
    if (f != null && t != null) await load(f, t, force: true);
  }
}

extension ReviewAccess on AppState {
  ReviewCtl reviewFor(Product p, [int? no]) {
    final n = no ?? versionNoFor(p);
    return cached('${business!.id}/r/${p.id}/$n', () => ReviewCtl(this, p.id, n));
  }

  ConsultCtl consultFor(Product p, int no) => cached('${business!.id}/k/${p.id}/$no', () => ConsultCtl(this, p.id, no));

  CompareCtl compareFor(Product p) => cached('${business!.id}/cmp/${p.id}', () => CompareCtl(this, p.id));
}
