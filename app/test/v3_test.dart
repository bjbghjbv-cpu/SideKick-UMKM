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
import 'package:sidekick_app/screens/data_chat.dart';
import 'package:sidekick_app/screens/reviews.dart';
import 'package:sidekick_app/ui/labels.dart';

http.Response _json(Object o, [int s = 200]) => http.Response(jsonEncode(o), s, headers: {'content-type': 'application/json; charset=utf-8'});

const _p = '/businesses/b1/products/p1';

Map<String, dynamic> _day(String d, String status, [String? u]) => {'date': d, 'status': status, 'units': u};

// 14 days 16-29 Nov 2026, Saturdays (21, 28 Nov) high; forecast 1-7 Dec, Saturday 5 Dec highest.
List<Map<String, dynamic>> _cal() => [
      for (var i = 16; i <= 29; i++) _day('2026-11-$i', 'terjual', (i == 21 || i == 28) ? '14' : '8'),
    ];

Map<String, dynamic> _summary({String? pct = '20.0', String? note, bool spike = false}) => {
      'period': {'from': '2026-12-01', 'to': '2026-12-07'},
      'total': '84.00',
      'peak': {'date': '2026-12-05', 'units': '18.00', 'weekday': 'Sabtu'},
      'last_sale_date': '2026-11-29',
      'baseline': {'from': '2026-11-23', 'to': '2026-11-29', 'units': '70', 'complete': true, 'missing_days': 0},
      'change_units': '14',
      'change_pct': pct,
      'baseline_note': note,
      'spike': spike ? {'weekday': 'Sabtu', 'ratio': 1.6, 'hits': '4 dari 4'} : null,
      'suggestion': spike ? 'Periksa kesiapan tim untuk Sabtu, 5 Des 2026 karena penjualan pada 4 dari 4 Sabtu terakhir lebih tinggi dari rata-rata harian.' : null,
    };

Map<String, dynamic> _sales({bool available = true, Map<String, dynamic>? summary, String? reason, String? note, List<Map<String, dynamic>>? cal}) => {
      'product_id': 'p1', 'variant': {'id': null, 'name': null, 'kind': 'tanpa_varian'}, 'unit': 'per bungkus', 'data_revision': 1, 'window': 7,
      'period': {'first': '2026-11-16', 'last': '2026-11-29', 'days': 14},
      'calendar': cal ?? _cal(),
      'status_counts': {'terjual': 14, 'nol terkonfirmasi': 0, 'stok habis': 0, 'hilang': 0},
      'total_units': '140', 'trend': null, 'trend_note': null, 'trends': {}, 'trend_notes': {},
      'forecast': {
        'available': available, 'reason': reason, 'cutoff': '2026-11-29', 'horizon': 7, 'unit': 'per bungkus',
        'method': 'Holt-Winters (tren redaman, musiman 7 hari)', 'eligible_days': 30, 'run_start': '2026-10-31',
        'values': available
            ? [for (var i = 1; i <= 7; i++) {'date': '2026-12-0$i', 'units': i == 5 ? '18.00' : '11.00'}]
            : <Object>[],
        'note': note, 'summary': available ? (summary ?? _summary()) : null,
        'filter_note': 'Filter 7 atau 30 hari hanya mengubah tampilan tren.', 'stored': false,
      },
      'stored_forecast': null, 'unspecified': {'units': '0', 'days': 0, 'rows': 0, 'note': ''}, 'variants': [], 'sources': {},
    };

class Api {
  Api(Map<String, dynamic> sales) {
    gets['$_p/ops/sales'] = sales;
    gets['$_p/ops/inputs'] = {'params': {}, 'stock': {'latest': null, 'history': []}};
    gets['$_p/ops/plans'] = {'plans': <Object>[]};
    gets['$_p/ops/forecasts'] = {'forecasts': <Object>[], 'summary': <Object>[]};
    gets['$_p/sources'] = {'product_id': 'p1', 'data_revision': 1, 'sources': {'ulasan': {'count': 0}, 'transaksi': {'count': 14}, 'stok': {'count': 0}, 'pasokan': {'count': 0}, 'pemakaian': {'count': 0}}, 'release': null};
    gets['$_p/release'] = {'product_id': 'p1', 'released': true, 'release': null};
    gets['$_p/review-links'] = {'links': []};
    gets['$_p/reviews'] = {'total': 0, 'reviews': []};
    gets['$_p/themes'] = {'period': null, 'unique_total': 0, 'unanalysed_in_period': 0, 'priorities': [], 'hypotheses': [], 'origins': [], 'analysis': null, 'provider': {'available': false}};
  }
  final gets = <String, Object>{};
  final posts = <http.Request>[];
  late final client = MockClient((req) async {
    if (req.method == 'GET') {
      final v = gets[req.url.path];
      return v == null ? _json({'message': 'x', 'code': 'no_run'}, 404) : _json(v);
    }
    posts.add(req);
    return _json({'message': 'Deret belum memenuhi syarat.'}, 409);
  });
}

AppState _app(Api m) {
  final a = AppState(api: ApiClient(client: m.client, baseUrl: 'http://t'), store: MemoryStore())..api.token = 't';
  a.business = Business('b1', 'Toko Uji', 1, 1, plan: 'pro');
  a.businesses = [a.business!];
  a.products = [
    Product('p1', 1, ProductVersion(productId: 'p1', versionNo: 1, stage: 'Sudah dijual', name: 'Keripik', description: 'd', industry: 'F&B', price: '10000.00', unit: 'per bungkus', target: 't', variants: []))
  ];
  return a;
}

Future<void> _settle(WidgetTester t) async {
  for (var i = 0; i < 6; i++) {
    await t.pump(const Duration(milliseconds: 80));
  }
}

Future<Api> _open(WidgetTester t, Map<String, dynamic> sales, {int tab = 1}) async {
  t.view.physicalSize = const Size(390, 3400);
  t.view.devicePixelRatio = 1;
  addTearDown(t.view.reset);
  final m = Api(sales);
  await t.pumpWidget(AppScope(state: _app(m), child: MaterialApp(navigatorKey: rootNavigatorKey, theme: buildTheme(), home: PostReleaseScreen(productId: 'p1', initialTab: tab))));
  await _settle(t);
  return m;
}

bool _hasText(String needle) => find.byWidgetPredicate((w) => w is Text && (w.data ?? '').contains(needle)).evaluate().isNotEmpty;

void main() {
  const gone = ['Rencana produksi', 'Rencana pengadaan', 'Kebutuhan kapasitas', 'Stok layak jual', 'Pasokan pasti', 'Kapasitas', 'Batch', 'Sales Analysis Agent', 'Inventory and Production Agent', 'Tren aktual di atas', 'Filter 7 atau 30', 'Simpan prakiraan', 'MAE'];

  testWidgets('tanpa stok/rencana: 7 tanggal, total, hari ramai, pembanding bertanggal; teks rencana hilang', (t) async {
    await _open(t, _sales());
    expect(find.text('Prediksi Permintaan 7 Hari'), findsWidgets);
    expect(find.text('1 Des 2026 – 7 Des 2026'), findsOneWidget);
    expect(find.text('Data terakhir: 29 Nov 2026'), findsOneWidget);
    expect(find.text('Perkiraan berdasarkan penjualan usaha'), findsOneWidget);
    expect(find.text('84 bungkus'), findsOneWidget);
    expect(find.text('Sabtu, 5 Des 2026 · 18 bungkus'), findsOneWidget);
    expect(find.textContaining('+14 bungkus (+20%)'), findsOneWidget);
    expect(find.textContaining('23 Nov 2026 – 29 Nov 2026'), findsOneWidget);
    await t.ensureVisible(find.text('Lihat sebagai tabel'));
    await t.tap(find.text('Lihat sebagai tabel'));
    await _settle(t);
    for (var i = 1; i <= 7; i++) {
      expect(find.text('$i Des 2026'), findsOneWidget, reason: 'tanggal prediksi $i');
    }
    for (final g in gone) {
      expect(find.textContaining(g), findsNothing, reason: g);
    }
    expect(find.text('Simpan prakiraan'), findsNothing); // only inside the collapsed detail
    expect(find.text('Aktual'), findsWidgets);
    expect(find.text('Prediksi'), findsWidgets);
  });

  testWidgets('change_pct null + baseline_note: tidak ada tanda persen', (t) async {
    await _open(t, _sales(summary: _summary(pct: null, note: 'Pembanding nol: lihat selisih unit')));
    expect(find.textContaining('Pembanding nol: lihat selisih unit'), findsOneWidget);
    expect(find.textContaining('+14 bungkus'), findsOneWidget);
    expect(_hasText('%'), isFalse);
  });

  testWidgets('spike null: tanpa chip dan tanpa kartu saran', (t) async {
    await _open(t, _sales());
    expect(find.textContaining('Potensi lonjakan'), findsNothing);
    expect(find.textContaining('Periksa kesiapan tim'), findsNothing);
  });

  testWidgets('spike ada: chip dan kartu saran', (t) async {
    await _open(t, _sales(summary: _summary(spike: true)));
    expect(find.textContaining('Potensi lonjakan'), findsOneWidget);
    expect(find.textContaining('Periksa kesiapan tim untuk Sabtu'), findsOneWidget);
  });

  testWidgets('available:false: alasan bertanggal + Lengkapi data penjualan; grafik aktual tetap', (t) async {
    const why = 'Penjualan terakhir tercatat 20 Nov 2026. Lengkapi penjualan 21 Nov 2026 sampai 29 Nov 2026 agar prediksi 7 hari ke depan bisa dibuat.';
    await _open(t, _sales(available: false, reason: why));
    expect(find.text(why), findsOneWidget);
    expect(find.text('Lengkapi data penjualan'), findsOneWidget);
    expect(find.byKey(const Key('trend-card')), findsOneWidget);
    expect(find.text('Konsultasikan'), findsOneWidget); // still asks about the actual data
    expect(find.text('Total perkiraan 7 hari'), findsNothing);
  });

  testWidgets('kalender kosong: StateCard kosong + Unggah data penjualan', (t) async {
    await _open(t, _sales(available: false, reason: 'Belum ada data penjualan.', cal: []));
    expect(find.byKey(const Key('state-empty')), findsOneWidget);
    expect(find.text('Unggah data penjualan'), findsOneWidget);
  });

  testWidgets('Konsultasikan meneruskan produk dan periode yang tampil', (t) async {
    await _open(t, _sales());
    await t.ensureVisible(find.text('Konsultasikan'));
    await t.tap(find.text('Konsultasikan'));
    await _settle(t);
    final s = t.widget<DataChatScreen>(find.byType(DataChatScreen));
    expect(s.product.id, 'p1');
    expect(s.period, ('2026-12-01', '2026-12-07'));
  });

  testWidgets('Lihat detail tertutup; terbuka memuat metode, catatan, Simpan prakiraan (Pro)', (t) async {
    await _open(t, _sales(note: 'Penjualan 30 Nov 2026–30 Nov 2026 belum tercatat; prediksi dihitung dari data sampai 29 Nov 2026.'));
    expect(find.textContaining('Holt-Winters'), findsNothing);
    expect(find.textContaining('Hari tanpa catatan tidak dihitung nol'), findsNothing);
    await t.ensureVisible(find.text('Lihat detail'));
    await t.tap(find.text('Lihat detail'));
    await _settle(t);
    expect(find.textContaining('Holt-Winters'), findsOneWidget);
    expect(find.textContaining('30 hari lengkap'), findsOneWidget);
    expect(find.textContaining('Hari tanpa catatan tidak dihitung nol'), findsOneWidget);
    expect(find.textContaining('belum tercatat'), findsOneWidget);
    expect(find.text('Simpan prakiraan'), findsOneWidget);
  });

  testWidgets('V4: label asal ada di legenda "Aktual", bukan di kepala kartu grafik; sumbu "<satuan> per hari"', (t) async {
    await _open(t, _sales());
    final card = find.byKey(const Key('trend-card'));
    final title = t.getTopLeft(find.descendant(of: card, matching: find.text('Penjualan aktual dan prediksi')));
    final badge = t.getTopLeft(find.descendant(of: card, matching: find.byType(OriginLabel)));
    expect(find.descendant(of: card, matching: find.byType(OriginLabel)), findsOneWidget);
    expect(badge.dy, greaterThan(title.dy + 20)); // below the head, in the legend row
    expect(find.descendant(of: find.widgetWithText(Row, 'Aktual'), matching: find.byType(OriginLabel)), findsWidgets);
    expect(find.text('Prediksi · Perkiraan'), findsOneWidget);
    expect(find.text('bungkus per hari'), findsOneWidget);
    expect(find.textContaining('sumbu bawah'), findsNothing);
  });

  testWidgets('V4: tombol Tanya Data Usaha di dashboard 03.2 dibuka tanpa periode', (t) async {
    await _open(t, _sales(), tab: 0);
    await t.tap(find.widgetWithText(OutlinedButton, 'Tanya Data Usaha'));
    await _settle(t);
    expect(t.widget<DataChatScreen>(find.byType(DataChatScreen)).period, isNull);
    expect(find.textContaining('Periode:'), findsNothing);
  });

  testWidgets('dashboard: tab Prediksi dan akses langsung dari tab lain', (t) async {
    await _open(t, _sales(), tab: 0);
    expect(find.text('Prediksi'), findsWidgets);
    expect(find.text('Penjualan'), findsNothing);
    await t.tap(find.widgetWithText(OutlinedButton, 'Prediksi Permintaan 7 Hari'));
    await _settle(t);
    expect(find.text('Total perkiraan 7 hari'), findsOneWidget);
  });
}
