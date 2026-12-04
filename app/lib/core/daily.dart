import 'package:flutter/widgets.dart';

import 'analysis.dart' show Json;
import 'api.dart';
import 'app_state.dart';
import 'quota.dart';

class DailyDecision {
  DailyDecision(this.decision, this.note);
  final String decision; // diterima | ditunda | ditolak
  final String? note;
  String get label => switch (decision) { 'diterima' => 'Diterima', 'ditunda' => 'Ditunda', _ => 'Ditolak' };
}

class DailyAction {
  DailyAction(this.j);
  final Json j;
  String get id => j['id'];
  String get kind => j['kind'];
  String get productId => j['product_id'];
  String get productName => j['product_name'] ?? '';
  String get versionId => j['version_id'];
  int get versionNo => (j['version_no'] as num).toInt();
  String get title => j['title'];
  String get reason => j['reason'];
  String get target => j['target']; // ulasan | penjualan | simulasi | rekomendasi
  List<String> get origins => [for (final o in (j['origins'] as List)) '$o'];
  List<Json> get refs => [for (final r in (j['refs'] as List)) r as Json];
  String get reviewStatus => (j['review'] as Json)['status'];
  DailyDecision? get decision {
    final d = j['decision'] as Json?;
    return d == null ? null : DailyDecision(d['decision'], d['note'] as String?);
  }
}

/// F13 Ringkasan Harian of the active business. Everything shown comes from GET daily-summary; nothing is computed here.
class DailyCtl extends ChangeNotifier implements Closable {
  DailyCtl(this.app, this.businessId);
  final AppState app;
  final String businessId;

  List<DailyAction> actions = [];
  Json? next;
  String date = '';
  bool loaded = false, loading = false, failed = false;
  String? decideError, decidingId;
  bool _closed = false;
  final _keys = <String, String>{}; // one Idempotency-Key per action+decision+note, kept until it succeeds

  Future<void> load() async {
    if (loading) return;
    loading = true;
    failed = false;
    notifyListeners();
    try {
      final j = await app.api.get('/businesses/$businessId/daily-summary') as Json;
      if (_closed) return;
      actions = [for (final a in (j['actions'] as List)) DailyAction(a as Json)];
      next = j['next'] as Json?;
      date = '${j['date']}';
      loaded = true;
      app.maybeNotifyDaily(this);
    } on NetworkFailure {
      failed = !loaded;
    } on ApiException {
      failed = !loaded;
    }
    loading = false;
    if (!_closed) notifyListeners();
  }

  /// Saves the owner's decision on the product the server resolved for this action, then reloads the summary.
  Future<bool> decide(DailyAction a, String decision, String? note) async {
    final n = (note ?? '').trim();
    final k = _keys.putIfAbsent('${a.id}|$decision|$n', newIdempotencyKey);
    decidingId = a.id;
    decideError = null;
    notifyListeners();
    try {
      await app.api.post('/businesses/$businessId/daily-actions/${a.id}/decision',
          body: {'decision': decision, if (n.isNotEmpty) 'note': n}, headers: {'Idempotency-Key': k});
      _keys.remove('${a.id}|$decision|$n');
      decidingId = null;
      loading = false;
      await load();
      return true;
    } on ApiException catch (e) {
      decideError = e.message;
      if (e.status < 500) _keys.remove('${a.id}|$decision|$n');
    } on NetworkFailure {
      decideError = 'Keputusan belum tersimpan. Periksa koneksi lalu coba lagi.';
    }
    decidingId = null;
    if (!_closed) notifyListeners();
    return false;
  }

  @override
  void close() {
    _closed = true;
  }
}

DailyCtl dailyCtl(AppState app) => app.cached('daily:${app.business!.id}', () => DailyCtl(app, app.business!.id));
