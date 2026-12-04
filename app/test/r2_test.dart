// R2: edit a version in place (PATCH), revise from the selected version, results of the NEW content, delete flows.
import 'dart:async';
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';
import 'package:sidekick_app/core/api.dart';
import 'package:sidekick_app/core/app_state.dart';
import 'package:sidekick_app/core/models.dart';
import 'package:sidekick_app/core/nav.dart';
import 'package:sidekick_app/core/storage.dart';
import 'package:sidekick_app/core/theme.dart';
import 'package:sidekick_app/screens/home.dart';
import 'package:sidekick_app/screens/profile.dart';

http.Response _json(Object? o, [int s = 200]) =>
    http.Response(jsonEncode(o), s, headers: {'content-type': 'application/json; charset=utf-8'});

/// A small stand-in for the backend: versions with stable numbers, PATCH marks the old result needs_retest,
/// delete-impact, soft deletes. Records every request so tests can prove what was (not) sent.
class Srv {
  final calls = <http.Request>[];
  final bodies = <String>[];
  final versions = <int, Map<String, dynamic>>{
    1: _v(1, 'Es krim rasa bawang', 'per pcs', '40000.00', 'Mahasiswa'),
    2: _v(2, 'Es krim yoghurt', 'per kg', '70000.00', 'Pelanggan gym'),
  };
  int nextNo = 3;
  bool deleted = false;
  Map<int, Map<String, dynamic>> runs = {}; // version no -> run json
  Completer<void>? deleteGate;
  int deleteConflict = 0; // 1 = DELETE version answers 409 last_version
  int polls = 0;

  static Map<String, dynamic> _v(int n, String name, String unit, String price, String target) => {
        'version_id': 'v$n', 'version_no': n, 'product_id': 'p1', 'business_id': 'b1', 'stage': 'Prarilis', 'name': name,
        'description': 'Deskripsi $name', 'industry': 'F&B', 'price': price, 'currency': 'IDR', 'unit': unit, 'target': target,
        'region': null, 'variants': [], 'analysed': false,
      };

  Map<String, dynamic> get product {
    final nos = versions.keys.toList()..sort();
    return {
      'product_id': 'p1', 'business_id': 'b1', 'version_count': nos.length, 'version_nos': nos, 'next_version_no': nextNo,
      'latest_version': versions[nos.last],
    };
  }

  Map<String, dynamic> run(String status, {bool stale = false}) => {
        'run_id': 'r${runs.length}', 'status': status, 'mode': 'live', 'steps': [], 'completed_steps': status == 'selesai' ? 7 : 2,
        'total_steps': 7, 'can_retry': false, 'is_current': !stale, 'needs_retest': stale,
        if (stale) 'needs_retest_reason': 'Harga berubah setelah analisis terakhir.',
      };

  Iterable<http.Request> where(String m, Pattern p) => calls.where((r) => r.method == m && r.url.path.contains(p));

  late final client = MockClient((req) async {
    calls.add(req);
    bodies.add(req.body);
    final path = req.url.path;
    final m = req.method;
    final ver = RegExp(r'/versions/(\d+)').firstMatch(path);
    final no = ver == null ? null : int.parse(ver.group(1)!);
    if (path == '/businesses/b1') return _json({'business_id': 'b1', 'name': 'U', 'product_count': 1, 'product_limit': 5});
    if (path == '/businesses/b1/products' && m == 'GET') return _json({'products': deleted ? [] : [product]});
    if (path.endsWith('/product-draft')) return m == 'GET' ? _json({'data': null}) : _json({'saved': true});
    if (path == '/businesses/b1/products/p1/delete-impact') {
      return _json({'product_id': 'p1', 'soft_delete': true, 'note': 'Data disimpan di server tetapi tidak ditampilkan lagi.',
        'versions': versions.length, 'personas': 3, 'analysis_runs': 2, 'recommendation_runs': 0, 'real_tests': 1, 'customer_reviews': 4,
        'transactions': 9, 'stock_snapshots': 0, 'data_imports': 1, 'whatif_scenarios': 0, 'ops_plans': 0});
    }
    if (path == '/businesses/b1/products/p1' && m == 'DELETE') {
      await deleteGate?.future;
      deleted = true;
      return http.Response('', 204);
    }
    if (path == '/businesses/b1/products/p1' && m == 'PUT') {
      final b = jsonDecode(req.body) as Map<String, dynamic>;
      versions[nextNo] = {..._v(nextNo, b['name'], b['unit'], '${b['price']}.00', b['target']), 'description': b['description']};
      nextNo++;
      return _json(product);
    }
    if (path == '/businesses/b1/products/p1') return _json(product);
    if (path == '/businesses/b1/products/p1/versions' && m == 'GET') {
      final nos = versions.keys.toList()..sort();
      return _json({'versions': [for (final n in nos) versions[n]]});
    }
    if (no != null && path.endsWith('/delete-impact')) {
      return _json({'product_id': 'p1', 'version_no': no, 'soft_delete': true, 'is_last': versions.length == 1,
        'note': 'Data disimpan di server tetapi tidak ditampilkan lagi.', 'analysis_runs': 1, 'recommendation_runs': 0,
        'real_tests': 0, 'hypotheses': 2, 'messages': 5});
    }
    if (no != null && m == 'DELETE' && path.endsWith('/versions/$no')) {
      if (deleteConflict == 1) return _json({'message': 'Versi terakhir tidak bisa dihapus.', 'code': 'last_version'}, 409);
      await deleteGate?.future;
      versions.remove(no);
      return http.Response('', 204);
    }
    if (no != null && m == 'PATCH') {
      final b = jsonDecode(req.body) as Map<String, dynamic>;
      versions[no] = {...versions[no]!, ...b};
      if (runs[no] != null) runs[no] = run('selesai', stale: true);
      return _json({...versions[no]!, 'analysed': runs[no] != null});
    }
    if (no != null && m == 'GET' && path.endsWith('/versions/$no')) return _json(versions[no]);
    if (no != null && path.endsWith('/analysis-run')) {
      final r = runs[no];
      if (r == null) return _json({'message': 'Belum ada', 'code': 'no_run'}, 404);
      if (r['status'] == 'berjalan' && ++polls >= 1) runs[no] = run('selesai');
      return _json(runs[no]);
    }
    if (no != null && m == 'POST' && path.endsWith('/analysis-runs')) {
      polls = -1;
      runs[no] = run('berjalan');
      return _json(runs[no], 202);
    }
    if (no != null && path.endsWith('/competitors')) {
      return _json({'offers': [], 'product': {'price': versions[no]!['price'], 'unit': versions[no]!['unit']}, 'research_status': 'none_verified', 'research_message': 'Tidak ada pesaing terverifikasi.'});
    }
    if (no != null && path.endsWith('/reactions')) {
      final n = versions[no]!['name'];
      return _json({'personas': [{'persona_id': 'pe1', 'position': 1, 'profile': {'label': 'Rina'}, 'state': 'selesai', 'attitude': 'Ragu',
        'reason': 'Menimbang $n', 'quote': null, 'assumption': null, 'evidence_ids': [], 'origin': 'Simulasi AI'}],
        'origins': ['Simulasi AI'], 'counts': {'Tertarik': 0, 'Ragu': 1, 'Menolak': 0, 'gagal': 0, 'menunggu': 0, 'total_persona': 1}});
    }
    if (no != null && path.endsWith('/readiness')) return _json({'status': 'Revisi Dulu', 'computed_status': 'Revisi Dulu', 'reasons': [], 'missing': []});
    if (no != null && path.endsWith('/readiness/history')) return _json({'assessments': []});
    if (no != null && path.endsWith('/criteria')) return _json({'criteria': []});
    if (no != null && path.endsWith('/real-tests')) return _json({'tests': []});
    if (no != null && path.endsWith('/decisions')) return _json({'decisions': []});
    if (path.endsWith('/hypotheses')) return _json({'hypotheses': []});
    if (path.endsWith('/chat-quota')) return _json({'limit': 10, 'used': 0, 'remaining': 10, 'reset_at': '2026-12-04T00:00:00+07:00', 'timezone': 'Asia/Jakarta'});
    return _json({'message': 'x'}, 404);
  });
}

Future<AppState> _app(Srv s) async {
  final a = AppState(api: ApiClient(client: s.client, baseUrl: 'http://t'), store: MemoryStore())..api.token = 't';
  a.business = Business('b1', 'U', 1, 5);
  a.ownerName = 'Pemilik';
  await a.refreshProducts(silent: true);
  return a;
}

void _phone(WidgetTester t) {
  t.view.physicalSize = const Size(780, 3600);
  t.view.devicePixelRatio = 2;
  addTearDown(t.view.reset);
}

Future<void> _open(WidgetTester t, AppState app, {String label = 'buka'}) async {
  _phone(t);
  await t.pumpWidget(AppScope(
      state: app,
      child: MaterialApp(
          navigatorKey: rootNavigatorKey,
          theme: buildTheme(),
          home: Scaffold(
              body: Builder(
                  builder: (c) => TextButton(
                      onPressed: () => Navigator.of(c).push(MaterialPageRoute(builder: (_) => const ProductDetailScreen(productId: 'p1'))),
                      child: Text(label)))))));
  await t.tap(find.text(label));
  await t.pumpAndSettle();
}

Future<void> _tap(WidgetTester t, String text) async {
  await t.ensureVisible(find.text(text));
  await t.tap(find.text(text));
  await t.pumpAndSettle();
}

void main() {
  testWidgets('edit V1 in place: PATCH of the changed field only, number stays, no new version, old result needs retest', (t) async {
    final s = Srv()..runs[1] = Srv().run('selesai');
    final app = await _app(s);
    await _open(t, app);
    await _tap(t, 'Versi 1');
    await _tap(t, 'Edit versi ini');
    expect(find.textContaining('Menyimpan perubahan pada V1 (nomor versi tetap; hasil analisis lama ditandai perlu diuji ulang)'), findsOneWidget);
    expect(find.widgetWithText(TextField, 'Es krim rasa bawang'), findsOneWidget, reason: 'the form shows the SELECTED version');
    await t.enterText(find.byKey(const Key('f-price')), '45.000');
    await _tap(t, 'Simpan perubahan pada V1');
    final patches = s.where('PATCH', '/versions/1').toList();
    expect(patches.length, 1);
    expect(jsonDecode(patches.single.body), {'price': '45000'}, reason: 'only what changed');
    expect(s.where('PUT', '/products/p1'), isEmpty);
    expect(s.where('POST', '/products'), isEmpty);
    expect(s.versions.keys, [1, 2], reason: 'no new version, number kept');
    expect(find.text('Versi 1'), findsOneWidget);
    expect(find.textContaining('Perlu diuji ulang'), findsWidgets, reason: 'banner reloaded from the fresh controller');
    expect(find.text('Analisis Produk'), findsOneWidget);
    expect(s.where('POST', '/analysis-runs'), isEmpty, reason: 'editing never calls the AI');
  });

  testWidgets('edit V1 three times: still one V1 (three PATCH, zero POST/PUT)', (t) async {
    final s = Srv();
    final app = await _app(s);
    await _open(t, app);
    await _tap(t, 'Versi 1');
    for (final p in ['41.000', '42.000', '43.000']) {
      await _tap(t, 'Edit versi ini');
      await t.enterText(find.byKey(const Key('f-price')), p);
      await _tap(t, 'Simpan perubahan pada V1');
    }
    expect(s.where('PATCH', '/versions/1').length, 3);
    expect(s.versions.length, 2);
    expect(s.where('PUT', '/products/p1'), isEmpty);
  });

  testWidgets('save without change: no PATCH, no POST, says "Tidak ada perubahan"', (t) async {
    final s = Srv()..runs[2] = Srv().run('selesai');
    final app = await _app(s);
    await _open(t, app);
    await _tap(t, 'Edit versi ini');
    await _tap(t, 'Simpan perubahan pada V2');
    expect(s.where('PATCH', '/versions'), isEmpty);
    expect(s.where('POST', '/'), isEmpty);
    expect(find.textContaining('Tidak ada perubahan'), findsOneWidget);
    expect(find.text('Analisis Produk'), findsOneWidget, reason: 'the valid result is not cancelled');
  });

  testWidgets('revise from the SELECTED older version: form shows V1, PUT creates V3 and V1/V2 stay', (t) async {
    final s = Srv();
    final app = await _app(s);
    await _open(t, app);
    await _tap(t, 'Versi 1');
    await _tap(t, 'Revisi produk');
    expect(find.textContaining('Membuat versi baru V3 dari V1 (V1 tetap tersimpan dan bisa dibandingkan)'), findsOneWidget);
    expect(find.widgetWithText(TextField, 'Es krim rasa bawang'), findsOneWidget);
    await t.enterText(find.byKey(const Key('f-name')), 'Es krim rasa bawang v3');
    await _tap(t, 'Simpan sebagai versi 3');
    expect(s.where('PUT', '/products/p1').length, 1);
    expect(s.where('PATCH', '/versions'), isEmpty);
    expect(s.versions.keys, [1, 2, 3]);
    expect(find.text('Versi 3'), findsOneWidget);
  });

  testWidgets('U3 detail: "Analisis Produk" is the primary action; it opens the summary of the SELECTED version without any POST', (t) async {
    final s = Srv()..runs[2] = Srv().run('selesai');
    final app = await _app(s);
    await _open(t, app);
    expect(find.widgetWithText(FilledButton, 'Analisis Produk'), findsOneWidget);
    expect(find.text('Lihat tanggapan persona'), findsNothing, reason: 'personas are inside the analysis screen, not the detail');
    expect(find.text('Uji versi ini'), findsNothing);
    await _tap(t, 'Analisis Produk');
    expect(find.text('Riset pesaing'), findsWidgets);
    expect(find.text('Tanggapan persona'), findsWidgets);
    expect(find.text('Rekomendasi kesiapan'), findsWidgets);
    expect(find.textContaining('Revisi Dulu'), findsWidgets, reason: 'readiness status with its own label');
    expect(find.textContaining('1 Ragu'), findsWidgets);
    expect(find.text('Jalankan analisis'), findsNothing, reason: 'a current saved result is opened, not re-run');
    expect(s.where('POST', ''), isEmpty, reason: 'opening the screen never calls the AI');
    await _tap(t, 'Lihat tanggapan persona');
    expect(find.textContaining('Menimbang Es krim yoghurt'), findsOneWidget);
    expect(s.where('GET', '/versions/2/reactions'), isNotEmpty);
    expect(s.where('GET', '/versions/1/reactions'), isEmpty);
    expect(s.where('POST', ''), isEmpty);
  });

  testWidgets('U3 analysis screen: untested version shows its status and ONE run action; opening posts nothing, the button posts once', (t) async {
    final s = Srv();
    final app = await _app(s);
    await _open(t, app);
    await _tap(t, 'Analisis Produk');
    expect(find.textContaining('belum diuji'), findsWidgets);
    expect(s.where('POST', ''), isEmpty);
    await _tap(t, 'Jalankan analisis');
    expect(s.where('POST', '/versions/2/analysis-runs').length, 1);
  });

  testWidgets('U3 analysis screen: changed content shows the reason and "Uji ulang"; opening posts nothing', (t) async {
    final s = Srv()..runs[2] = Srv().run('selesai', stale: true);
    final app = await _app(s);
    await _open(t, app);
    await _tap(t, 'Analisis Produk');
    expect(find.textContaining('Harga berubah setelah analisis terakhir.'), findsWidgets);
    expect(s.where('POST', ''), isEmpty);
    expect(find.text('Uji ulang'), findsOneWidget);
  });

  testWidgets('U3 V1 selected while V2 is latest: summary, results and Kembali all stay on V1', (t) async {
    final s = Srv()..runs[1] = Srv().run('selesai')..runs[2] = Srv().run('selesai');
    final app = await _app(s);
    await _open(t, app);
    await _tap(t, 'Versi 1');
    s.calls.clear(); // the detail loaded V2 first, before V1 was picked; only what follows counts
    await _tap(t, 'Analisis Produk');
    expect(find.textContaining('Es krim rasa bawang · versi 1'), findsOneWidget);
    expect(s.where('GET', '/versions/2/reactions'), isEmpty);
    expect(s.where('GET', '/versions/2/competitors'), isEmpty);
    await _tap(t, 'Lihat tanggapan persona');
    expect(find.textContaining('Menimbang Es krim rasa bawang'), findsOneWidget);
    await t.tap(find.byTooltip('Kembali'));
    await t.pumpAndSettle();
    expect(find.text('Riset pesaing'), findsWidgets); // back on the summary, still V1
    expect(find.textContaining('versi 1'), findsWidgets);
    await t.tap(find.byTooltip('Kembali'));
    await t.pumpAndSettle();
    expect(app.versionNoFor(app.products.single), 1);
    expect(t.widget<ChoiceChip>(find.widgetWithText(ChoiceChip, 'Versi 1')).selected, isTrue);
    expect(find.text('Analisis Produk'), findsOneWidget);
    expect(s.where('GET', '/versions/2/reactions'), isEmpty);
    expect(s.where('POST', ''), isEmpty);
  });

  testWidgets('needs_retest: banner + reason + "Uji ulang" posts one new analysis; progress then new reactions, not the old text', (t) async {
    final s = Srv()..runs[2] = Srv().run('selesai', stale: true);
    final app = await _app(s);
    await _open(t, app);
    await _tap(t, 'Analisis Produk');
    await _tap(t, 'Uji ulang');
    expect(s.where('POST', '/versions/2/analysis-runs').length, 1);
    expect(find.textContaining('Perbandingan Pesaing'), findsOneWidget, reason: 'stays in the flow, on the new run');
    await t.pump(const Duration(seconds: 3));
    await t.pumpAndSettle(const Duration(seconds: 3));
    expect(find.textContaining('Perlu diuji ulang'), findsNothing);
    expect(find.text('Lihat tanggapan persona'), findsOneWidget);
  });

  testWidgets('revise & retest: new version, analysis starts on V3 at once, then "Lihat tanggapan persona" opens V3', (t) async {
    final s = Srv();
    final app = await _app(s);
    _phone(t);
    final p = app.products.single;
    await t.pumpWidget(AppScope(
        state: app,
        child: MaterialApp(
            navigatorKey: rootNavigatorKey,
            theme: buildTheme(),
            home: Scaffold(
                body: Builder(
                    builder: (c) => TextButton(
                        onPressed: () => Navigator.of(c).push(MaterialPageRoute(builder: (_) => ProfileScreen(stage: stageIdea, product: p, versionNo: 2, thenAnalyse: true))),
                        child: const Text('revisi')))))));
    await t.tap(find.text('revisi'));
    await t.pumpAndSettle();
    await t.enterText(find.byKey(const Key('f-name')), 'Es krim yoghurt protein');
    await _tap(t, 'Simpan sebagai versi 3');
    expect(s.where('POST', '/versions/3/analysis-runs').length, 1, reason: 'the NEW version is analysed, not V2');
    expect(s.where('POST', '/versions/2/analysis-runs'), isEmpty);
    await t.pump(const Duration(seconds: 3));
    await t.pumpAndSettle(const Duration(seconds: 3));
    await _tap(t, 'Lihat tanggapan persona');
    expect(find.textContaining('Menimbang Es krim yoghurt protein'), findsOneWidget);
    expect(find.textContaining('bawang'), findsNothing);
  });

  testWidgets('delete version: dialog names product + V2 + impact; Batal sends nothing; confirm sends one DELETE, V1 remains selected', (t) async {
    final s = Srv();
    final app = await _app(s);
    await _open(t, app);
    await t.tap(find.byTooltip('Tindakan produk'));
    await t.pumpAndSettle();
    await t.tap(find.text('Hapus versi ini'));
    await t.pumpAndSettle();
    expect(find.text('Hapus versi V2?'), findsOneWidget);
    expect(find.textContaining('Es krim yoghurt, versi 2'), findsOneWidget);
    expect(find.textContaining('2 hipotesis'), findsOneWidget);
    expect(find.textContaining('tidak ditampilkan lagi'), findsOneWidget);
    expect(t.widget<TextButton>(find.widgetWithText(TextButton, 'Batal')).autofocus, isTrue, reason: 'Batal is the default focus');
    await t.tap(find.text('Batal'));
    await t.pumpAndSettle();
    expect(s.where('DELETE', '/'), isEmpty);
    await t.tap(find.byTooltip('Tindakan produk'));
    await t.pumpAndSettle();
    await t.tap(find.text('Hapus versi ini'));
    await t.pumpAndSettle();
    s.deleteGate = Completer();
    await t.tap(find.text('Hapus versi V2'));
    await t.tap(find.text('Hapus versi V2'), warnIfMissed: false); // double tap
    await t.pump();
    s.deleteGate!.complete();
    await t.pumpAndSettle();
    expect(s.where('DELETE', '/versions/2').length, 1);
    expect(s.versions.keys, [1]);
    expect(find.text('Es krim rasa bawang'), findsWidgets, reason: 'a valid remaining version is shown');
    expect(app.versionNoFor(app.products.single), 1);
  });

  testWidgets('delete a version of three: numbers stay 1 and 3, no renumbering', (t) async {
    final s = Srv();
    s.versions[3] = Srv._v(3, 'Es krim v3', 'per kg', '71000.00', 'Gym');
    final app = await _app(s);
    await _open(t, app);
    await _tap(t, 'Versi 2');
    await t.tap(find.byTooltip('Tindakan produk'));
    await t.pumpAndSettle();
    await t.tap(find.text('Hapus versi ini'));
    await t.pumpAndSettle();
    await t.tap(find.text('Hapus versi V2'));
    await t.pumpAndSettle();
    expect(find.text('Versi 1'), findsOneWidget);
    expect(find.text('Versi 2'), findsNothing);
    expect(find.text('Versi 3'), findsOneWidget);
  });

  testWidgets('last version: 409 last_version explains and offers "Hapus produk" with its own confirmation', (t) async {
    final s = Srv();
    s.versions.remove(2);
    final app = await _app(s);
    await _open(t, app);
    await t.tap(find.byTooltip('Tindakan produk'));
    await t.pumpAndSettle();
    await t.tap(find.text('Hapus versi ini'));
    await t.pumpAndSettle();
    expect(find.text('Ini versi terakhir'), findsOneWidget);
    expect(s.where('DELETE', '/'), isEmpty);
    await t.tap(find.widgetWithText(FilledButton, 'Hapus produk'));
    await t.pumpAndSettle();
    expect(find.textContaining('Hapus produk Es krim rasa bawang?'), findsOneWidget, reason: 'a separate confirmation');
    expect(find.textContaining('Ikut tersembunyi'), findsOneWidget);
    expect(s.where('DELETE', '/'), isEmpty);
    await t.tap(find.text('Batal'));
    await t.pumpAndSettle();
  });

  testWidgets('409 last_version on DELETE (race) shows the same explanation', (t) async {
    final s = Srv()..deleteConflict = 1;
    final app = await _app(s);
    await _open(t, app);
    await t.tap(find.byTooltip('Tindakan produk'));
    await t.pumpAndSettle();
    await t.tap(find.text('Hapus versi ini'));
    await t.pumpAndSettle();
    await t.tap(find.text('Hapus versi V2'));
    await t.pumpAndSettle();
    expect(find.text('Ini versi terakhir'), findsOneWidget);
    await t.tap(find.text('Batal'));
    await t.pumpAndSettle();
  });

  testWidgets('delete product: impact + soft-delete note, Escape cancels, confirm removes it and returns to the root', (t) async {
    final s = Srv();
    final app = await _app(s);
    await _open(t, app);
    await t.tap(find.byTooltip('Tindakan produk'));
    await t.pumpAndSettle();
    await t.tap(find.text('Hapus produk'));
    await t.pumpAndSettle();
    expect(find.text('Hapus produk Es krim yoghurt?'), findsOneWidget);
    expect(find.textContaining('4 ulasan pelanggan'), findsOneWidget);
    expect(find.textContaining('9 transaksi'), findsOneWidget);
    expect(find.textContaining('disimpan di server tetapi tidak ditampilkan lagi'), findsOneWidget);
    await t.sendKeyEvent(LogicalKeyboardKey.escape);
    await t.pumpAndSettle();
    expect(find.text('Hapus produk Es krim yoghurt?'), findsNothing);
    expect(s.where('DELETE', '/'), isEmpty);
    await t.tap(find.byTooltip('Tindakan produk'));
    await t.pumpAndSettle();
    await t.tap(find.text('Hapus produk'));
    await t.pumpAndSettle();
    await t.tap(find.widgetWithText(FilledButton, 'Hapus produk'));
    await t.pumpAndSettle();
    expect(s.where('DELETE', '/products/p1').length, 1);
    expect(app.products, isEmpty, reason: 'gone from the list');
    expect(find.text('buka'), findsOneWidget, reason: 'back at the root');
  });

  testWidgets('older version on screen carries ITS OWN name in the context bar, not the latest name', (t) async {
    final s = Srv()..runs[1] = Srv().run('selesai');
    final app = await _app(s);
    await _open(t, app);
    await _tap(t, 'Versi 1');
    await _tap(t, 'Analisis Produk');
    await _tap(t, 'Lihat tanggapan persona');
    expect(find.textContaining('Es krim rasa bawang · versi 1'), findsOneWidget);
    expect(find.textContaining('Es krim yoghurt · versi 1'), findsNothing);
  });
}
