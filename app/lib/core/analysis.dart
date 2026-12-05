import 'dart:async';

import 'package:flutter/widgets.dart';

import 'api.dart';
import 'app_state.dart';
import 'models.dart';
import 'quota.dart';

typedef Json = Map<String, dynamic>;

const runningStatuses = {'antre', 'berjalan'};

/// One analysis run view (F03/F04) for a product version. Lives in AppState's cache, so leaving and
/// returning to the screen resumes the same run; the success acknowledgement is only set when this
/// controller itself observed the run finishing, so it can never replay.
class AnalysisCtl extends ChangeNotifier implements Closable {
  AnalysisCtl(this.app, this.productId, this.versionNo, {this.pollEvery = const Duration(seconds: 2), this.maxPoll = const Duration(minutes: 12)});
  final AppState app;
  final String productId;
  final int versionNo;
  Duration pollEvery;
  /// The server heals a dead run after 10 minutes; polling a still-"running" run beyond this stops instead of spinning forever.
  final Duration maxPoll;
  DateTime? _pollSince;
  bool get pollingActive => _poll?.isActive ?? false;
  bool pollGaveUp = false;

  Json? run, comps, reacts;
  ProductVersion? version;
  bool loaded = false, starting = false, busy = false;
  String? loadError, actionError;
  bool celebrating = false;
  String _key = newIdempotencyKey();
  Timer? _poll, _celebrate;
  int _attached = 0;
  bool _closed = false;
  bool _polling = false;

  String get _biz => '/businesses/${app.business!.id}';
  String get _ver => '$_biz/products/$productId/versions/$versionNo';
  String get idempotencyKey => _key;

  String? get status => run?['status'] as String?;
  bool get running => starting || runningStatuses.contains(status);
  bool get terminal => run != null && !runningStatuses.contains(status);
  bool get notConfigured =>
      status == 'gagal' && ((run?['steps'] as List?) ?? const []).any((s) => (s as Map)['step'] == 'layanan');
  List<Json> get offers => [for (final o in (comps?['offers'] as List? ?? const [])) o as Json];
  List<Json> get personas => [for (final o in (reacts?['personas'] as List? ?? const [])) o as Json];
  bool get isPersonal => run?['mode'] == 'personal';

  /// The shown run was made for an older content of this version (edited since): readable, never presented as current.
  bool get needsRetest => run?['needs_retest'] == true;
  String get retestReason => (run?['needs_retest_reason'] as String?) ?? 'Isi versi ini berubah setelah analisis terakhir.';

  /// Set by the screen that opens this view to start at once (after "Revisi & Uji Ulang" / "Uji versi ini");
  /// consumed once, only when there is nothing current to show.
  bool autoStart = false;

  /// idle / thinking / success / needsEvidence, derived only from real run state.
  String get mascot {
    if (running) return 'thinking';
    if (celebrating) return 'success';
    if (!terminal) return 'idle';
    if (status == 'sebagian' || status == 'gagal' || offers.isEmpty || comps?['research_failed'] == true) return 'needsEvidence';
    return 'idle';
  }

  @override
  void notifyListeners() {
    if (!_closed) super.notifyListeners();
  }

  void attach() {
    _attached++;
    _pollSince = null;
    pollGaveUp = false;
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

  Future<void> load() async {
    loadError = null;
    try {
      if (version == null) {
        try {
          final j = await app.api.get('/businesses/${app.business!.id}/products/$productId/versions');
          for (final v in (j['versions'] as List)) {
            if (v['version_no'] == versionNo) version = ProductVersion.fromJson(v);
          }
        } on ApiException {
          // the version name is cosmetic; the run view still works
        }
      }
      try {
        run = await app.api.get('$_ver/analysis-run') as Json;
      } on ApiException catch (e) {
        if (e.code != 'no_run') rethrow;
        run = null;
      }
      loaded = true;
      if (run != null) await _afterRun();
    } on NetworkFailure {
      loadError = 'Tidak dapat terhubung ke server. Hasil terakhir tetap ditampilkan; coba lagi.';
    } on ApiException catch (e) {
      loadError = e.message;
    }
    notifyListeners();
    _ensurePolling();
    if (autoStart && loaded && loadError == null && (run == null || needsRetest) && !running) {
      autoStart = false;
      await start();
    }
  }

  Future<void> _afterRun() async {
    if (runningStatuses.contains(status)) return;
    await _fetchResults();
  }

  Future<void> _fetchResults() async {
    final q = {'run_id': run!['run_id'] as String};
    try {
      comps = await app.api.get('$_ver/competitors', query: q) as Json;
      reacts = await app.api.get('$_ver/reactions', query: q) as Json;
    } on NetworkFailure {
      loadError = 'Hasil belum dapat dimuat. Periksa koneksi lalu coba lagi.';
    } on ApiException catch (e) {
      loadError = e.message;
    }
  }

  void _ensurePolling() {
    if (_closed || _attached == 0 || !running || (_poll?.isActive ?? false)) return;
    _pollSince ??= DateTime.now();
    _poll = Timer.periodic(pollEvery, (_) => _tick());
  }

  Future<void> _tick() async {
    if (_polling || _closed) return;
    _polling = true;
    try {
      final wasRunning = running;
      run = await app.api.get('$_ver/analysis-run') as Json;
      if (runningStatuses.contains(status) && DateTime.now().difference(_pollSince!) > maxPoll) {
        _poll?.cancel();
        pollGaveUp = true;
      }
      if (!runningStatuses.contains(status)) {
        _poll?.cancel();
        _pollSince = null;
        await _fetchResults();
        if (wasRunning && status == 'selesai' && offers.isNotEmpty) {
          celebrating = true;
          _celebrate?.cancel();
          _celebrate = Timer(const Duration(milliseconds: 3200), () {
            celebrating = false;
            notifyListeners();
          });
        }
      }
      loadError = pollGaveUp ? 'Analisis belum selesai dan server tidak memberi kabar baru. Muat ulang halaman ini atau coba lagi nanti.' : null;
    } on NetworkFailure {
      // a missed poll is not a failure; keep the last real state and try again
    } on ApiException catch (e) {
      loadError = e.message;
    } finally {
      _polling = false;
    }
    notifyListeners();
  }

  /// Starts the analysis. A double click reuses the same key (same run). The key is renewed once the
  /// server gave a definitive answer that failed, because it replays the old result for the same key.
  Future<void> start() async {
    if (starting) return;
    starting = true;
    autoStart = false;
    actionError = null;
    if (needsRetest) {
      _key = newIdempotencyKey(); // a retest is a new run; the old key would replay the old answer
      comps = null; // old results must not pass as current while the new run works
      reacts = null;
    }
    notifyListeners();
    try {
      final r = await app.api.post('$_ver/analysis-runs', body: {}, headers: {'Idempotency-Key': _key}) as Json;
      run = r;
      if (r['status'] == 'gagal') _key = newIdempotencyKey();
    } on NetworkFailure {
      actionError = 'Tidak dapat terhubung ke server. Coba lagi; permintaan tidak akan terkirim dua kali.';
    } on ApiException catch (e) {
      actionError = e.message;
      _key = newIdempotencyKey();
    }
    starting = false;
    _pollSince = null;
    if (terminal) await _fetchResults();
    notifyListeners();
    _ensurePolling();
  }

  /// Retry: failed start (service not configured) begins again with a new key; otherwise only the
  /// failed steps (or one persona) are repeated by the server.
  Future<void> retry({String? personaId}) async {
    if (busy) return;
    if (personaId == null && (notConfigured || run == null)) {
      _key = newIdempotencyKey();
      return start();
    }
    busy = true;
    actionError = null;
    notifyListeners();
    try {
      run = await app.api.post('$_biz/analysis-runs/${run!['run_id']}/retry',
          body: {'persona_id': ?personaId}) as Json;
    } on NetworkFailure {
      actionError = 'Tidak dapat terhubung ke server. Coba lagi.';
    } on ApiException catch (e) {
      actionError = e.message;
    }
    busy = false;
    _pollSince = null;
    notifyListeners();
    _ensurePolling();
  }

  /// U1: nothing verified in the owner's area -> repeat only the research step on the surrounding city/regency.
  Future<void> expand() async {
    if (busy || run == null) return;
    busy = true;
    actionError = null;
    notifyListeners();
    try {
      run = await app.api.post('$_biz/analysis-runs/${run!['run_id']}/expand-research', body: {}) as Json;
    } on NetworkFailure {
      actionError = 'Tidak dapat terhubung ke server. Coba lagi.';
    } on ApiException catch (e) {
      actionError = e.message;
    }
    busy = false;
    _pollSince = null;
    notifyListeners();
    _ensurePolling();
  }
}

/// Persona interview history (F05) for one persona of one version. Owns the draft text.
class ChatCtl extends ChangeNotifier implements Closable {
  ChatCtl(this.app, this.productId, this.versionNo, this.personaId);
  final AppState app;
  final String productId, personaId;
  final int versionNo;
  final draft = TextEditingController();

  List<Json> messages = [];
  bool loaded = false, sending = false, loadFailed = false;
  String? error;
  bool selecting = false;
  final Set<String> selected = {};
  bool _closed = false;

  String get _path => '/businesses/${app.business!.id}/products/$productId/versions/$versionNo/personas/$personaId/interview';

  @override
  void notifyListeners() {
    if (!_closed) super.notifyListeners();
  }

  @override
  void close() {
    _closed = true;
  }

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
      final j = await app.api.post('$_path/messages', body: {'message': text}) as Json;
      messages = [
        ...messages,
        {...(j['user_message'] as Json)},
        {...(j['reply'] as Json)},
      ];
      if (draft.text.trim() == text) draft.clear(); // keep anything typed while waiting
      if (j['quota'] is Map) app.setQuota(Quota.fromJson(j['quota'] as Json));
    } on NetworkFailure {
      error = 'Tidak dapat terhubung ke server. Pesanmu tetap di kolom; kirim lagi setelah koneksi pulih.';
    } on ApiException catch (e) {
      error = e.message;
      if (e.status == 429) {
        final reset = e.extra['reset_at'] as String?;
        final limit = (e.extra['limit'] as num?)?.toInt();
        if (reset != null) {
          app.setQuota(Quota(limit: limit, used: limit ?? 0, remaining: 0, resetAt: DateTime.parse(reset).toLocal()));
        }
      } else {
        app.refreshQuota(); // a failed call returns its unit; show the real number
      }
    }
    sending = false;
    notifyListeners();
  }

  void toggleSelecting() {
    selecting = !selecting;
    if (!selecting) selected.clear();
    notifyListeners();
  }

  void toggle(String id) {
    selected.contains(id) ? selected.remove(id) : selected.add(id);
    notifyListeners();
  }
}

/// Saved hypotheses (F05) of one version.
class HypothesisCtl extends ChangeNotifier implements Closable {
  HypothesisCtl(this.app, this.productId, this.versionNo);
  final AppState app;
  final String productId;
  final int versionNo;
  List<Json> items = [];
  bool loaded = false, saving = false;
  String? error;
  bool _closed = false;

  String get _path => '/businesses/${app.business!.id}/products/$productId/versions/$versionNo/hypotheses';

  @override
  void notifyListeners() {
    if (!_closed) super.notifyListeners();
  }

  @override
  void close() => _closed = true;

  Future<void> load() async {
    try {
      final j = await app.api.get(_path) as Json;
      items = [for (final h in (j['hypotheses'] as List)) h as Json];
      loaded = true;
      error = null;
    } on NetworkFailure {
      error = 'Hipotesis belum dapat dimuat.';
    } on ApiException catch (e) {
      error = e.message;
    }
    notifyListeners();
  }

  Future<bool> save(String statement, List<String> messageIds) async {
    if (saving) return false;
    saving = true;
    error = null;
    notifyListeners();
    var ok = false;
    try {
      await app.api.post(_path, body: {'statement': statement, 'message_ids': messageIds});
      ok = true;
      saving = false;
      await load();
    } on NetworkFailure {
      error = 'Tidak dapat terhubung ke server. Hipotesis belum tersimpan.';
    } on ApiException catch (e) {
      error = e.message;
    }
    saving = false;
    notifyListeners();
    return ok;
  }
}

extension CtlAccess on AppState {
  AnalysisCtl analysisFor(Product p, [int? no]) {
    final n = no ?? versionNoFor(p);
    return cached('${business!.id}/a/${p.id}/$n', () => AnalysisCtl(this, p.id, n));
  }

  ChatCtl chatFor(Product p, int no, String personaId) =>
      cached('${business!.id}/c/${p.id}/$no/$personaId', () => ChatCtl(this, p.id, no, personaId));

  HypothesisCtl hypothesesFor(Product p, int no) =>
      cached('${business!.id}/h/${p.id}/$no', () => HypothesisCtl(this, p.id, no));
}
