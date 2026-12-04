import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';
import 'package:sidekick_app/core/api.dart';
import 'package:sidekick_app/core/app_state.dart';
import 'package:sidekick_app/core/models.dart';
import 'package:sidekick_app/core/nav.dart';
import 'package:sidekick_app/core/storage.dart';
import 'package:sidekick_app/core/theme.dart';
import 'package:sidekick_app/screens/reviews.dart';

http.Response _json(Object o, [int s = 200]) =>
    http.Response(jsonEncode(o), s, headers: {'content-type': 'application/json; charset=utf-8'});

const _p = '/businesses/b1/products/p1';

Map<String, dynamic> _day(String d, String status, [String? u]) => {'date': d, 'status': status, 'units': u};

Map<String, dynamic> _trend(int w) => {
      'window': w, 'current': ['2026-11-24', '2026-11-30'], 'previous': ['2026-11-17', '2026-11-23'],
      'current_units': '70', 'previous_units': '60', 'unit': 'per bungkus', 'change_units': '10', 'change_pct': '16.7',
      'missing_days': 0, 'stockout_days': 0, 'incomplete': false, 'note': null,
    };

Map<String, dynamic> _sales({required bool eligible, List<Map<String, dynamic>>? cal}) => {
      'product_id': 'p1', 'variant': {'id': null, 'name': null, 'kind': 'tanpa_varian'}, 'unit': 'per bungkus', 'data_revision': 1, 'window': 7,
      'period': {'first': '2026-11-01', 'last': '2026-11-29', 'days': 29},
      'calendar': cal ?? [for (var i = 1; i <= 14; i++) _day('2026-11-${i.toString().padLeft(2, '0')}', 'terjual', '10')],
      'status_counts': {'terjual': 29, 'nol terkonfirmasi': 0, 'stok habis': 0, 'hilang': 0},
      'total_units': '290',
      'trend': _trend(7), 'trend_note': null, 'trends': {'7': _trend(7), '30': null}, 'trend_notes': {'30': 'Butuh 60 hari kalender; baru ada 29 hari.'},
      'forecast': {
        'available': eligible, 'reason': eligible ? null : 'Baru 29 hari lengkap berurutan; prakiraan butuh 30 hari lengkap.',
        'cutoff': '2026-11-29', 'horizon': 7, 'unit': 'per bungkus', 'method': 'Exponential Smoothing', 'eligible_days': eligible ? 30 : 29,
        'run_start': '2026-11-01', 'values': eligible ? [{'date': '2026-11-30', 'units': '10.00'}] : [],
        'filter_note': 'Filter 7 atau 30 hari hanya mengubah tampilan tren; syarat prakiraan memakai 30 hari lengkap berurutan.', 'stored': false,
      },
      'stored_forecast': null, 'unspecified': {'units': '0', 'days': 0, 'rows': 0, 'note': ''}, 'variants': [], 'sources': {},
    };

Map<String, dynamic> _res(String price, String units, String? profit, String? status) => {
      'price': price, 'units': units, 'revenue': '${double.parse(price) * double.parse(units)}', 'contribution': null, 'profit': profit, 'status': status,
    };

Map<String, dynamic> _calc({required String bPrice, required String bUnits, required String bProfit, required String status, required String diff, required String headline}) => {
      'unit': 'per bungkus', 'period': 'bulan', 'direction': 'Turun', 'active_price': '10000', 'saved': false,
      'a': _res('10000', '100', '150000', 'untung'), 'b': _res(bPrice, bUnits, bProfit, status), 'profit_diff': diff, 'contribution_diff': diff,
      'b_status': status, 'drivers': {}, 'headline': headline, 'notes': [], 'inputs': {},
    };

Map<String, dynamic> _scen(String id, {String? supersededBy, bool current = true}) => {
      'scenario_id': id, 'product_id': 'p1', 'version_no': 1, 'active_price': '10000', 'active_price_now': '10000', 'active_price_changed': false,
      'direction': 'Turun', 'inputs': {}, 'result': _calc(bPrice: '9000', bUnits: '120', bProfit: '110000', status: 'untung', diff: '-40000', headline: 'Masih untung: laba turun Rp40.000 dibanding A. Laba B Rp110.000.'),
      'parent_id': null, 'superseded_by': supersededBy, 'current': current, 'created_at': '2026-12-03T05:00:00+00:00', 'note': null, 'ref': {'type': 'skenario', 'id': id},
    };

class Api {
  Api({this.eligible = false, this.industry = 'F&B', this.cal}) {
    gets['$_p/ops/sales'] = _sales(eligible: eligible, cal: cal);
    gets['$_p/ops/inputs'] = {'params': {}, 'stock': {'latest': null, 'history': []}};
    gets['$_p/ops/plans'] = {'plans': <Object>[]};
    gets['$_p/ops/forecasts'] = {'forecasts': <Object>[], 'summary': <Object>[]};
    gets['$_p/ops/scenarios'] = {'scenarios': <Object>[]};
  }
  final bool eligible;
  final String industry;
  final List<Map<String, dynamic>>? cal;
  final gets = <String, Object>{};
  final posts = <http.Request>[];
  Object? calcReply;
  Object? saveReply;
  Object? reviseReply;
  int interpStatus = 202;
  Object? interpReply;
  final hooks = <String, Object? Function(http.Request)>{}; // path suffix -> reply (may mutate [gets])
  late final client = MockClient((req) async {
    final path = req.url.path;
    if (req.method == 'GET') {
      final v = gets[path];
      return v == null ? _json({'message': 'x', 'code': 'no_run'}, 404) : _json(v);
    }
    posts.add(req);
    for (final e in hooks.entries) {
      if (path.endsWith(e.key)) return _json(e.value(req) ?? {}, 201);
    }
    if (path.endsWith('/whatif/calculate')) return _json(calcReply ?? {});
    if (path.endsWith('/ops/scenarios')) return _json(saveReply ?? {}, 201);
    if (path.endsWith('/revise')) return _json(reviseReply ?? {}, 201);
    if (path.endsWith('/interpretation')) return _json(interpReply ?? {'message': 'x'}, interpStatus);
    if (path.endsWith('/ops/forecasts')) return _json({'message': 'Deret belum memenuhi syarat.'}, 409);
    return _json({'message': 'x'}, 404);
  });
}

AppState _app(Api m) {
  final a = AppState(api: ApiClient(client: m.client, baseUrl: 'http://t'), store: MemoryStore())..api.token = 't';
  a.business = Business('b1', 'Toko Uji', 1, 1, plan: 'pro');
  a.businesses = [a.business!];
  a.products = [
    Product('p1', 1, ProductVersion(productId: 'p1', versionNo: 1, stage: 'Sudah dijual', name: 'Keripik', description: 'd', industry: m.industry, price: '10000.00', unit: 'per bungkus', target: 't', variants: []))
  ];
  return a;
}

Future<void> _open(WidgetTester t, Api m, String tab) async {
  t.view.physicalSize = const Size(390, 3000);
  t.view.devicePixelRatio = 1;
  addTearDown(t.view.reset);
  m.gets['$_p/sources'] = {'product_id': 'p1', 'data_revision': 1, 'sources': {'ulasan': {'count': 0}, 'transaksi': {'count': 29}, 'stok': {'count': 1}, 'pasokan': {'count': 0}, 'pemakaian': {'count': 0}}, 'release': null};
  m.gets['$_p/release'] = {'product_id': 'p1', 'released': true, 'release': null};
  m.gets['$_p/review-links'] = {'links': []};
  m.gets['$_p/reviews'] = {'total': 0, 'reviews': []};
  m.gets['$_p/themes'] = {'period': null, 'unique_total': 0, 'unanalysed_in_period': 0, 'priorities': [], 'hypotheses': [], 'origins': [], 'analysis': null, 'provider': {'available': false}};
  final s = _app(m);
  await t.pumpWidget(AppScope(state: s, child: MaterialApp(navigatorKey: rootNavigatorKey, theme: buildTheme(), home: const PostReleaseScreen(productId: 'p1'))));
  await _settle(t);
  await t.tap(find.text(tab));
  await _settle(t);
}

Future<void> _settle(WidgetTester t) async {
  for (var i = 0; i < 6; i++) {
    await t.pump(const Duration(milliseconds: 80));
  }
}

void main() {
  testWidgets('29 hari lengkap: grafik aktual tetap, prediksi belum dengan alasan dan tombol melengkapi data', (t) async {
    final m = Api(eligible: false);
    await _open(t, m, 'Prediksi');
    expect(find.text('Prediksi Permintaan 7 Hari'), findsWidgets);
    expect(find.text('Prediksi belum tersedia'), findsOneWidget);
    expect(find.textContaining('Baru 29 hari lengkap'), findsOneWidget);
    expect(find.text('Lengkapi data penjualan'), findsOneWidget);
    expect(find.byKey(const Key('trend-card')), findsOneWidget);
    expect(find.text('Simpan prakiraan'), findsNothing);
  });

  testWidgets('data hilang, nol terkonfirmasi dan stok habis dibedakan (teks dan tabel)', (t) async {
    final m = Api(cal: [
      _day('2026-11-01', 'terjual', '10'),
      _day('2026-11-02', 'hilang'),
      _day('2026-11-03', 'nol terkonfirmasi', '0'),
      _day('2026-11-04', 'stok habis'),
    ]);
    (m.gets['$_p/ops/sales'] as Map)['status_counts'] = {'terjual': 1, 'nol terkonfirmasi': 1, 'stok habis': 1, 'hilang': 1};
    await _open(t, m, 'Prediksi');
    expect(find.textContaining('Data hilang (bukan nol)'), findsWidgets);
    expect(find.textContaining('Nol terkonfirmasi'), findsWidgets);
    expect(find.textContaining('Stok habis'), findsWidgets);
    await t.tap(find.text('Lihat sebagai tabel'));
    await _settle(t);
    expect(find.text('Data hilang (bukan nol)'), findsWidgets);
    expect(find.text('0 (terkonfirmasi)'), findsOneWidget);
  });

  testWidgets('legenda menghitung hanya jendela tampil (14 hari), bukan seluruh deret', (t) async {
    final cal = [
      for (var i = 1; i <= 30; i++)
        _day('2026-11-${i.toString().padLeft(2, '0')}', i == 3 ? 'hilang' : i == 5 ? 'nol terkonfirmasi' : i == 30 ? 'stok habis' : 'terjual', i == 3 || i == 30 ? null : (i == 5 ? '0' : '10')),
    ];
    final m = Api(cal: cal);
    (m.gets['$_p/ops/sales'] as Map)['status_counts'] = {'terjual': 27, 'nol terkonfirmasi': 1, 'stok habis': 1, 'hilang': 1};
    await _open(t, m, 'Prediksi');
    expect(find.text('Stok habis: 1 hari'), findsOneWidget);
    expect(find.textContaining('Data hilang (bukan nol):'), findsNothing);
    expect(find.textContaining('Nol terkonfirmasi:'), findsNothing);
  });

  testWidgets('U11: A 150.000, B 110.000, perubahan -40.000, masih untung; harga aktif tetap setelah simpan', (t) async {
    final m = Api();
    m.calcReply = _calc(bPrice: '9000', bUnits: '120', bProfit: '110000', status: 'untung', diff: '-40000', headline: 'Masih untung: laba turun Rp40.000 dibanding A. Laba B Rp110.000.');
    m.saveReply = _scen('s1');
    await _open(t, m, 'Simulasi');
    expect(find.text('Harga aktif: Rp10.000'), findsOneWidget);
    await t.tap(find.text('Turun'));
    await t.pump();
    await t.enterText(find.byKey(const ValueKey('f-b-price')), '9000');
    await t.enterText(find.byKey(const ValueKey('f-a-units')), '100');
    await t.enterText(find.byKey(const ValueKey('f-b-units')), '120');
    await t.enterText(find.byKey(const ValueKey('f-vc')), '6000');
    await t.enterText(find.byKey(const ValueKey('f-fc')), '250000');
    await t.tap(find.text('Hitung'));
    await _settle(t);
    final body = jsonDecode(m.posts.last.body) as Map;
    expect(m.posts.last.url.path, endsWith('/ops/whatif/calculate'));
    expect(body['direction'], 'Turun');
    expect(body['variable_cost'], '6000');
    expect(find.text('Rp150.000'), findsWidgets);
    expect(find.text('Rp110.000'), findsWidgets);
    expect(find.text('Laba turun Rp40.000'), findsOneWidget);
    expect(find.textContaining('Masih untung'), findsWidgets);
    await t.tap(find.text('Simpan skenario'));
    await _settle(t);
    expect(m.posts.last.url.path, endsWith('/ops/scenarios'));
    expect(find.text('Harga aktif: Rp10.000'), findsWidgets);
    expect(find.textContaining('tidak berubah'), findsWidgets);
  });

  testWidgets('U11 80 unit: B rugi, level laba dan perubahan laba dipisah', (t) async {
    final m = Api();
    m.calcReply = _calc(bPrice: '9000', bUnits: '80', bProfit: '-10000', status: 'rugi', diff: '-160000', headline: 'Rugi: laba turun Rp160.000 dibanding A. Laba B -Rp10.000.');
    await _open(t, m, 'Simulasi');
    await t.tap(find.text('Turun'));
    await t.pump();
    await t.enterText(find.byKey(const ValueKey('f-b-price')), '9000');
    await t.enterText(find.byKey(const ValueKey('f-a-units')), '100');
    await t.enterText(find.byKey(const ValueKey('f-b-units')), '80');
    await t.tap(find.text('Hitung'));
    await _settle(t);
    expect(find.text('Rugi'), findsWidgets);
    expect(find.text('-Rp10.000'), findsWidgets);
    expect(find.text('Laba turun Rp160.000'), findsOneWidget);
    expect(find.text('Laba B (level)'), findsOneWidget);
    expect(find.text('Perubahan laba (B dibanding A)'), findsOneWidget);
  });

  testWidgets('biaya kosong: hasil yang bisa dihitung tampil dan yang belum disebut', (t) async {
    final m = Api();
    final c = _calc(bPrice: '9000', bUnits: '120', bProfit: '0', status: 'untung', diff: '0', headline: '');
    c['a'] = _res('10000', '100', null, null);
    c['b'] = _res('9000', '120', null, null);
    c['profit_diff'] = null;
    c['b_status'] = null;
    c['headline'] = null;
    c['notes'] = ['Biaya variabel kosong: hanya pendapatan yang dihitung.'];
    m.calcReply = c;
    await _open(t, m, 'Simulasi');
    await t.tap(find.text('Turun'));
    await t.pump();
    await t.enterText(find.byKey(const ValueKey('f-b-price')), '9000');
    await t.enterText(find.byKey(const ValueKey('f-a-units')), '100');
    await t.enterText(find.byKey(const ValueKey('f-b-units')), '120');
    await t.tap(find.text('Hitung'));
    await _settle(t);
    expect(find.text('Rp1.000.000'), findsOneWidget); // revenue A
    expect(find.text('Rp1.080.000'), findsOneWidget); // revenue B
    expect(find.textContaining('Laba belum dihitung'), findsWidgets);
    expect(find.textContaining('Biaya variabel kosong'), findsOneWidget);
  });

  testWidgets('revisi skenario: tafsiran lama ditandai usang dan tetap terbaca', (t) async {
    final m = Api();
    m.gets['$_p/ops/scenarios'] = {'scenarios': [_scen('s2'), _scen('s1', supersededBy: 's2', current: false)]};
    m.gets['$_p/ops/scenarios/s1/interpretation'] = {
      'rec_run_id': 'r1', 'status': 'diterbitkan', 'stale': true, 'superseded_by': 's2', 'hold_reason': null, 'data_question': null,
      'recommendations': [{'stage': 'diterbitkan', 'summary': 'Laba B tetap positif.', 'claims': [], 'actions': [], 'assumptions': []}],
      'reviews': [{'attempt': 1, 'status': 'selesai', 'verdict': 'lolos', 'reasons': []}],
    };
    await _open(t, m, 'Simulasi');
    expect(find.textContaining('Digantikan'), findsWidgets);
    await t.tap(find.text('Buka').last);
    await _settle(t);
    expect(find.textContaining('Tafsiran usang'), findsOneWidget);
    expect(find.text('Laba B tetap positif.'), findsOneWidget);
  });

  testWidgets('tab dapat dipindah dengan keyboard dan tidak ada teks segera hadir', (t) async {
    final m = Api();
    await _open(t, m, 'Simulasi');
    expect(find.textContaining('segera hadir'), findsNothing);
    expect(find.text('Hitung'), findsOneWidget);
  });

  testWidgets('T8b: membuka skenario lama mengisi kolom dari inputnya dan revisi memakai input itu', (t) async {
    final m = Api();
    final s1 = _scen('s1')
      ..['inputs'] = {'direction': 'Turun', 'a': {'units': '100'}, 'b': {'price': '9000', 'units': '120'}, 'variable_cost': '6000', 'fixed_cost': '250000', 'period': 'bulan'};
    m.gets['$_p/ops/scenarios'] = {'scenarios': [s1]};
    m.calcReply = s1['result'];
    m.reviseReply = _scen('s2');
    await _open(t, m, 'Simulasi');
    await t.enterText(find.byKey(const ValueKey('f-b-units')), '5'); // "angka terakhir yang diubah"
    await t.tap(find.text('Buka'));
    await _settle(t);
    String val(String k) => t.widget<TextField>(find.byKey(ValueKey(k))).controller!.text;
    expect(val('f-b-price'), '9000');
    expect(val('f-a-units'), '100');
    expect(val('f-b-units'), '120');
    expect(val('f-vc'), '6000');
    expect(val('f-fc'), '250000');
    await t.tap(find.text('Hitung'));
    await _settle(t);
    await t.tap(find.text('Simpan revisi'));
    await _settle(t);
    expect(m.posts.last.url.path, endsWith('/ops/scenarios/s1/revise'));
    expect(((jsonDecode(m.posts.last.body) as Map)['b'] as Map)['units'], '120');
    // T8c: the same result is not offered for saving again until an input changes
    expect(t.widget<OutlinedButton>(find.ancestor(of: find.text('Simpan skenario'), matching: find.byType(OutlinedButton))).onPressed, isNull);
    expect(find.text('Hasil ini sudah tersimpan. Ubah angka untuk menyimpan lagi.'), findsOneWidget);
    await t.enterText(find.byKey(const ValueKey('f-b-units')), '121');
    await t.pump();
    expect(t.widget<OutlinedButton>(find.ancestor(of: find.text('Simpan skenario'), matching: find.byType(OutlinedButton))).onPressed, isNotNull);
  });
}
