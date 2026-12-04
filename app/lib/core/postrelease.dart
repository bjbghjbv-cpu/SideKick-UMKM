import 'dart:convert';

import 'package:flutter/widgets.dart';

import 'analysis.dart' show Json;
import 'api.dart';
import 'app_state.dart';
import 'quota.dart';

const maxImportBytes = 2000000; // same limit as the server (2 MB)

/// F08/F09 state of one product: per-source status, import preview/confirm, review themes, form links.
/// Cached in AppState (per product) so leaving and returning never restarts an analysis.
class PostCtl extends ChangeNotifier implements Closable {
  PostCtl(this.app, this.productId);
  final AppState app;
  final String productId;

  Json? sources, release, themes, pos, recon;
  bool posBusy = false;
  String? posError;
  List<Json> reviews = [], links = [], datasets = [];
  int reviewTotal = 0;
  bool loaded = false, analyzing = false, providerMissing = false;
  String? loadError, analyzeError, analyzeNote;
  bool _closed = false;

  String get _p => '/businesses/${app.business!.id}/products/$productId';

  Json? source(String k) => (sources?['sources'] as Map?)?[k] as Json?;
  int count(String k) => (source(k)?['count'] as num?)?.toInt() ?? 0;
  bool has(String k) => k == 'dataset' ? datasets.isNotEmpty : count(k) > 0;
  bool get hasReviews => has('ulasan');
  bool get hasAny => hasReviews || has('transaksi') || has('stok');
  int get unanalysed => (source('ulasan')?['unanalysed'] as num?)?.toInt() ?? 0;
  List<Json> get priorities => [for (final x in (themes?['priorities'] as List? ?? const [])) x as Json];
  List<Json> get hypotheses => [for (final x in (themes?['hypotheses'] as List? ?? const [])) x as Json];
  bool get analysisRunning => analyzing;

  /// "Terunggah 12 baris" / "Belum ada", from the API only.
  String statusOf(String k) {
    if (k == 'dataset') return datasets.isEmpty ? 'Belum ada' : 'Tersimpan ${datasets.length} dataset';
    final n = count(k);
    return n == 0 ? 'Belum ada' : 'Terunggah $n baris';
  }

  /// Origin of one review id (Data Aktual / Data Demo) from the loaded list.
  String? originOf(String reviewId) {
    for (final r in reviews) {
      if (r['review_id'] == reviewId) return r['origin'] as String?;
    }
    return null;
  }

  /// "formulir 3, marketplace 2": sources present among the loaded reviews.
  String get sourceSummary {
    final c = <String, int>{};
    for (final r in reviews) {
      c['${r['source']}'] = (c['${r['source']}'] ?? 0) + 1;
    }
    final e = c.entries.toList()..sort((a, b) => b.value.compareTo(a.value));
    return e.map((x) => '${x.key} ${x.value}').join(', ');
  }

  @override
  void notifyListeners() {
    if (!_closed) super.notifyListeners();
  }

  @override
  void close() => _closed = true;

  Future<void> load() async {
    loadError = null;
    try {
      sources = await app.api.get('$_p/sources') as Json;
      release = (await app.api.get('$_p/release') as Json)['release'] as Json?;
      links = [for (final l in ((await app.api.get('$_p/review-links')) as Json)['links'] as List) l as Json];
      final r = await app.api.get('$_p/reviews', query: {'limit': '500'}) as Json;
      reviews = [for (final x in r['reviews'] as List) x as Json];
      reviewTotal = (r['total'] as num).toInt();
      themes = await app.api.get('$_p/themes') as Json;
      await loadPos();
      await loadDatasets();
      final prov = themes?['provider'] as Map?;
      if (prov != null && prov['available'] == true) providerMissing = false;
      loaded = true;
    } on NetworkFailure {
      loadError = 'Tidak dapat terhubung ke server. Data terakhir tetap ditampilkan; coba lagi.';
    } on ApiException catch (e) {
      loadError = e.message;
    }
    notifyListeners();
  }

  /// Business datasets (S2). Optional like the kasir: a server without them keeps the rest of the screen working.
  Future<void> loadDatasets() async {
    try {
      datasets = [for (final d in ((await app.api.get('/businesses/${app.business!.id}/datasets')) as Json)['datasets'] as List) d as Json];
    } on ApiException {
      datasets = [];
    }
  }

  /// Reads a chosen file: delimiter, columns, what it can be used for and a suggested mapping. Writes nothing.
  Future<Json> analyzeFile(String csv, String name) async =>
      await app.api.send('POST', '$_p/imports/analyze', query: {'filename': name}, rawBody: csv, headers: {'Content-Type': 'text/csv; charset=utf-8'}) as Json;

  /// Dataset usaha (not sales): 'preview' or 'confirm' with the owner's confirmed column mapping.
  Future<Json> datasetCall(String action, String csv, Map<String, String> mapping, String name) async {
    final res = await app.api.send('POST', '/businesses/${app.business!.id}/datasets/$action',
        query: {'product_id': productId, 'mapping': jsonEncode(mapping), 'filename': name}, rawBody: csv, headers: {'Content-Type': 'text/csv; charset=utf-8'}) as Json;
    if (action == 'confirm') await load();
    return res;
  }

  Future<Json> datasetDetail(String id) async => await app.api.get('/businesses/${app.business!.id}/datasets/$id', query: {'product_id': productId}) as Json;

  /// Kasir source (F15). Optional: a server without it keeps the rest of the screen working.
  Future<void> loadPos() async {
    try {
      pos = await app.api.get('$_p/pos') as Json;
    } on ApiException {
      pos = null;
    }
  }

  Future<void> refreshPos() async {
    await loadPos();
    notifyListeners();
  }

  bool get posConnected => pos?['connected'] == true;
  String get posLabel => '${pos?['status_label'] ?? 'Adapter lokal (simulasi), bukan koneksi vendor'}';

  Future<void> _posCall(Future<void> Function() f) async {
    posBusy = true;
    posError = null;
    notifyListeners();
    try {
      await f();
    } on ApiException catch (e) {
      posError = e.message;
    } on NetworkFailure {
      posError = 'Tidak dapat terhubung ke server. Coba lagi.';
    }
    posBusy = false;
    notifyListeners();
  }

  /// The token goes to the server once and is never read back.
  Future<void> connectPos(String csv, String? token) => _posCall(() async {
        await app.api.send('PUT', '$_p/pos', body: {'kind': 'csv_generik', 'payload': csv, if ((token ?? '').trim().isNotEmpty) 'credential': token!.trim()});
        await loadPos();
      });

  Future<void> syncPos() => _posCall(() async {
        await app.api.post('$_p/pos/sync');
        await loadPos();
        await load();
        recon = null;
      });

  Future<void> reconcile() => _posCall(() async {
        recon = await app.api.get('$_p/pos/reconciliation') as Json;
      });

  /// Marks the latest version as the one being sold (same product id).
  Future<void> markReleased(int versionNo) async {
    await app.api.post('$_p/release', body: {'version_no': versionNo});
    await load();
  }

  Future<String> templateText(String kind) async => await app.api.send('GET', '$_p/import-template', query: {'kind': kind, 'format': 'csv'}, asText: true) as String;

  /// Preview (no write) or confirm. [csv] is pasted file text; [rows] a manual entry.
  Future<Json> importData(String kind, {String? csv, List<Map<String, String>>? rows, Map<String, String>? mapping, required bool confirm}) async {
    final path = '$_p/imports/${confirm ? 'confirm' : 'preview'}';
    final q = {'kind': kind, 'format': 'csv', if (mapping != null) 'mapping': jsonEncode(mapping)};
    final res = rows != null
        ? await app.api.send('POST', path, query: q, body: {'rows': rows})
        : await app.api.send('POST', path, query: q, rawBody: csv, headers: {'Content-Type': 'text/csv; charset=utf-8'});
    if (confirm) await load();
    return res as Json;
  }

  static bool tooBig(String text) => utf8.encode(text).length > maxImportBytes;

  /// Customer Feedback Agent over reviews without an analysis. 503 = provider not configured (reviews stay saved).
  Future<void> analyze() async {
    if (analyzing) return;
    analyzing = true;
    analyzeError = null;
    analyzeNote = null;
    notifyListeners();
    try {
      final j = await app.api.post('$_p/reviews/analyze') as Json;
      analyzeNote = j['status'] == 'tidak_ada' ? '${j['message']}' : null;
      providerMissing = false;
    } on ApiException catch (e) {
      if (e.code == 'provider_unavailable') {
        providerMissing = true;
      } else {
        analyzeError = e.message;
      }
    } on NetworkFailure {
      analyzeError = 'Tidak dapat terhubung ke server. Ulasan tetap tersimpan; coba lagi.';
    }
    analyzing = false;
    await load();
  }

  Future<String?> setCost(String themeId, String? raw) async {
    final t = raw?.trim() ?? '';
    final v = t.isEmpty ? null : double.tryParse(t.replaceAll('.', '').replaceAll(',', '.'));
    if (t.isNotEmpty && (v == null || v < 0)) return 'Isi biaya dengan angka rupiah, mis. 250000.';
    try {
      await app.api.patch('$_p/themes/$themeId', body: {'cost': v, 'cost_currency': 'IDR'});
    } on ApiException catch (e) {
      return e.message;
    } on NetworkFailure {
      return 'Tidak dapat terhubung ke server.';
    }
    await load();
    return null;
  }

  /// Creates a link; the full URL is returned once (the server does not show the token again).
  Future<String> createLink(String? label) async {
    final j = await app.api.post('$_p/review-links', body: {'label': label}) as Json;
    await load();
    return '${j['url']}';
  }

  Future<void> revokeLink(String id) async {
    await app.api.post('$_p/review-links/$id/revoke');
    await load();
  }
}

PostCtl postCtl(AppState app, String productId) => app.cached('post:${app.business!.id}:$productId', () => PostCtl(app, productId));
