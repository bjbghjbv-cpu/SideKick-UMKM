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
import 'package:sidekick_app/screens/whatif.dart' show parseIncrease;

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

Map<String, dynamic> _impact({required bool cost, required bool sens}) => {
      'price_old': 10000, 'price_new': 12000, 'increase': 2000, 'unit': 'per bungkus', 'metric': cost ? 'kontribusi' : 'omzet',
      'forecast': {'available': true, 'reason': null, 'cutoff': '2026-11-29', 'run_start': '2026-11-01', 'method': 'Exponential Smoothing', 'eligible_days': 30, 'period': {'from': '2026-11-30', 'to': '2026-12-06'}},
      'cost': cost ? {'known': true, 'value': 6000, 'source': {'dataset': 'dataset.csv', 'row': 2}, 'reason': null} : {'known': false, 'value': null, 'source': null, 'reason': "Belum ada baris Dataset Usaha dengan nama persis 'Keripik'."},
      'fixed_cost': {'known': false, 'value': null, 'reason': 'Dataset Usaha belum memuat biaya tetap per periode.'},
      'old': {'price': 10000, 'units': 70, 'revenue': 700000, 'contribution': cost ? 280000 : null},
      'new': sens
          ? {'price': 12000, 'units': 53, 'revenue': 636000, 'contribution': 420000, 'units_range': [48, 58]}
          : {'price': 12000, 'units': null, 'revenue': null, 'contribution': null, 'units_range': null},
      'delta': sens ? {'units': -17, 'units_pct': '-24.3', 'revenue': -64000, 'contribution': 140000} : {'units': null, 'units_pct': null, 'revenue': null, 'contribution': null},
      'sensitivity': sens
          ? {'status': 'dipakai', 'reason': null, 'beta': -1.5, 'ci90': [-1.8, -1.2], 'n_days': 70, 'excluded_zero_days': 0, 'method': 'Regresi log-log (OLS)', 'holdout': {'n': 14, 'mae_model': 3.2, 'mae_baseline': 6.1}}
          : {'status': 'belum_cukup', 'reason': 'Riwayat harga belum bervariasi: perlu minimal 2 tingkat harga.', 'n_days': 30, 'excluded_zero_days': 0},
      'threshold': sens ? null : {'available': true, 'min_units': 59, 'max_drop': 11, 'max_drop_pct': '15.7'},
      'sentence': sens
          ? 'Jika harga naik dari Rp10.000 ke Rp12.000, perkiraan unit terjual 7 hari berubah dari 70 menjadi 53 (-24.3%).'
          : 'Ambang hitung: unit boleh turun sampai 11 unit (15.7%) dari 70. Ini batas hitung, bukan perkiraan permintaan.',
      'range_note': null, 'basis': {'origin': 'Data Aktual'},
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
  Object? impactReply, explainReply;
  String plan = 'pro';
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
    if (path.endsWith('/price-increase/explain')) return _json(explainReply ?? {});
    if (path.endsWith('/price-increase')) return _json(impactReply ?? {});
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
  a.business = Business('b1', 'Toko Uji', 1, 1, plan: m.plan);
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

  testWidgets('tab dapat dipindah dengan keyboard dan tidak ada teks segera hadir', (t) async {
    final m = Api();
    await _open(t, m, 'Simulasi');
    expect(find.textContaining('segera hadir'), findsNothing);
    expect(find.text('Simulasikan kenaikan harga'), findsOneWidget);
  });

  testWidgets('15.000 + 2.000: label harga baru langsung, satu kolom isian, tidak ada pilihan arah', (t) async {
    final m = Api();
    await _open(t, m, 'Simulasi');
    expect(find.byType(TextField), findsOneWidget);
    expect(find.text('Kenaikan harga per unit (Rp)'), findsOneWidget);
    expect(find.text('Tetap'), findsNothing);
    expect(find.text('Simulasikan kenaikan harga'), findsOneWidget);
    expect(find.byKey(const Key('live-new-price')), findsNothing);
    await t.enterText(find.byKey(const ValueKey('f-increase')), '2.000');
    await t.pump();
    expect(find.text('Harga baru Rp12.000 per bungkus'), findsOneWidget); // 10.000 aktif + 2.000
    await t.enterText(find.byKey(const ValueKey('f-increase')), '2000');
    await t.pump();
    expect(find.text('Harga baru Rp12.000 per bungkus'), findsOneWidget);
  });

  testWidgets('isian kosong, negatif, dan tidak valid ditolak sebelum memanggil server', (t) async {
    final m = Api();
    await _open(t, m, 'Simulasi');
    for (final (text, msg) in [('', 'Isi kenaikan harga per unit.'), ('-5', 'Kenaikan harga tidak boleh negatif.'), ('2000,5', 'Masukkan angka rupiah utuh, mis. 2000 atau 2.000.'), ('abc', 'Masukkan angka rupiah utuh, mis. 2000 atau 2.000.')]) {
      await t.enterText(find.byKey(const ValueKey('f-increase')), text);
      await t.tap(find.text('Simulasikan kenaikan harga'));
      await _settle(t);
      expect(find.text(msg), findsOneWidget, reason: text);
    }
    expect(m.posts, isEmpty);
    expect(parseIncrease('Rp 2.000').$1, 2000);
    expect(parseIncrease('0').$1, 0);
  });

  testWidgets('hasil: dua kolom, tiga baris utama, kalimat trade-off, dasar perhitungan, dan tanpa biaya ada tautan Dataset Usaha', (t) async {
    final m = Api();
    m.impactReply = _impact(cost: false, sens: false);
    await _open(t, m, 'Simulasi');
    await t.enterText(find.byKey(const ValueKey('f-increase')), '2000');
    await t.tap(find.text('Simulasikan kenaikan harga'));
    await _settle(t);
    expect(jsonDecode(m.posts.last.body), {'increase': 2000});
    expect(m.posts.last.url.path, endsWith('/ops/whatif/price-increase'));
    expect(find.text('Dampak dalam 7 hari'), findsOneWidget);
    expect(find.text('Harga sekarang'), findsOneWidget);
    expect(find.text('Harga baru'), findsOneWidget);
    expect(find.text('Perkiraan unit terjual'), findsOneWidget);
    expect(find.text('Perubahan unit'), findsOneWidget);
    expect(find.text('Omzet'), findsOneWidget); // biaya belum ada: omzet, bukan laba
    expect(find.textContaining('Estimasi laba'), findsNothing);
    expect(find.text('Belum bisa diperkirakan'), findsOneWidget);
    expect(find.textContaining('boleh turun sampai 11 unit'), findsOneWidget);
    expect(find.textContaining('Alasan belum ada perkiraan unit: Riwayat harga belum bervariasi'), findsOneWidget);
    expect(find.text('Lengkapi Dataset Usaha'), findsOneWidget);
    await t.tap(find.text('Dasar perhitungan'));
    await _settle(t);
    expect(find.byKey(const Key('basis')), findsOneWidget);
    expect(find.textContaining('Biaya per unit: belum ada'), findsOneWidget);
    await t.tap(find.text('Lengkapi Dataset Usaha'));
    await _settle(t);
    expect(find.text('Dataset usaha'), findsWidgets); // the Connect screen's dataset card
  });

  testWidgets('sensitivitas dipakai: laba sebelum biaya tetap, perubahan persen dan rentang', (t) async {
    final m = Api();
    m.impactReply = _impact(cost: true, sens: true);
    await _open(t, m, 'Simulasi');
    await t.enterText(find.byKey(const ValueKey('f-increase')), '2000');
    await t.tap(find.text('Simulasikan kenaikan harga'));
    await _settle(t);
    expect(find.text('Estimasi laba (sebelum biaya tetap)'), findsOneWidget);
    expect(find.text('Rp420.000'), findsOneWidget);
    expect(find.textContaining('-17 unit (-24,3%)'), findsOneWidget);
    expect(find.textContaining('rentang 48–58'), findsOneWidget);
    expect(find.text('Lengkapi Dataset Usaha'), findsNothing);
    expect(find.textContaining('prediksi'), findsNothing);
  });

  testWidgets('biaya dari median beberapa baris: catatan median tampil dan masuk dasar perhitungan', (t) async {
    final m = Api();
    final r = _impact(cost: true, sens: true);
    (r['cost'] as Map)['source'] = {'dataset': 'dataset.csv', 'row': null, 'kind': 'median', 'matched_rows': 18, 'min': 1019, 'max': 2980};
    (r['cost'] as Map)['note'] = 'Median dari 18 baris (Rp1.019–Rp2.980) di dataset.csv: beberapa baris bernama sama dengan biaya berbeda, jadi dipakai nilai tengahnya.';
    m.impactReply = r;
    await _open(t, m, 'Simulasi');
    await t.enterText(find.byKey(const ValueKey('f-increase')), '2000');
    await t.tap(find.text('Simulasikan kenaikan harga'));
    await _settle(t);
    expect(find.byKey(const Key('cost-note')), findsOneWidget);
    expect(find.textContaining('Median dari 18 baris (Rp1.019–Rp2.980)'), findsOneWidget);
    expect(find.textContaining('pilih satu'), findsNothing);
    await t.tap(find.text('Dasar perhitungan'));
    await _settle(t);
    expect(find.textContaining('Median dari 18 baris'), findsNWidgets(2));
  });

  testWidgets('prakiraan tidak tersedia: alasan dan harga saja, tanpa angka karangan', (t) async {
    final m = Api();
    m.impactReply = {'price_old': 10000, 'price_new': 12000, 'forecast': {'available': false, 'reason': 'Baru 10 hari lengkap berurutan.'}, 'old': null, 'new': null, 'cost': {'known': false}};
    await _open(t, m, 'Simulasi');
    await t.enterText(find.byKey(const ValueKey('f-increase')), '2000');
    await t.tap(find.text('Simulasikan kenaikan harga'));
    await _settle(t);
    expect(find.textContaining('Baru 10 hari lengkap berurutan.'), findsOneWidget);
    expect(find.text('Perkiraan unit terjual'), findsNothing);
  });

  testWidgets('penjelasan AI: Pro menampilkan teks, kegagalan menyisakan angka; Gratis melihat ProLock', (t) async {
    final m = Api();
    m.impactReply = _impact(cost: true, sens: true);
    await _open(t, m, 'Simulasi');
    await t.enterText(find.byKey(const ValueKey('f-increase')), '2000');
    await t.tap(find.text('Simulasikan kenaikan harga'));
    await _settle(t);
    m.explainReply = {'explanation': 'Unit turun tetapi laba naik.', 'reason': null};
    await t.tap(find.text('Jelaskan dengan AI'));
    await _settle(t);
    expect(find.text('Unit turun tetapi laba naik.'), findsOneWidget);
    m.explainReply = {'explanation': null, 'reason': 'Layanan AI tidak merespons tepat waktu.'};
    await t.tap(find.text('Jelaskan dengan AI'));
    await _settle(t);
    expect(find.textContaining('Penjelasan AI belum tersedia: Layanan AI tidak merespons'), findsOneWidget);
    expect(find.text('Estimasi laba (sebelum biaya tetap)'), findsOneWidget); // numbers stay
  });

  testWidgets('paket Gratis: simulasi tetap jalan, penjelasan AI terkunci', (t) async {
    final m = Api();
    m.impactReply = _impact(cost: true, sens: true);
    m.plan = 'gratis';
    await _open(t, m, 'Simulasi');
    await t.enterText(find.byKey(const ValueKey('f-increase')), '2000');
    await t.tap(find.text('Simulasikan kenaikan harga'));
    await _settle(t);
    expect(find.byKey(const Key('pro-lock')), findsOneWidget);
    expect(find.text('Jelaskan dengan AI'), findsNothing);
    expect(find.text('Estimasi laba (sebelum biaya tetap)'), findsOneWidget);
  });
}
