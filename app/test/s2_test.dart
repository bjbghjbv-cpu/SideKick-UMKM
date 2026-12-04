import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';
import 'package:sidekick_app/core/api.dart';
import 'package:sidekick_app/core/app_state.dart';
import 'package:sidekick_app/core/models.dart';
import 'package:sidekick_app/core/nav.dart';
import 'package:sidekick_app/core/picker.dart';
import 'package:sidekick_app/core/storage.dart';
import 'package:sidekick_app/core/theme.dart';
import 'package:sidekick_app/screens/connect.dart';

import 's2_support.dart';

http.Response _json(Object o, [int s = 200]) => http.Response(jsonEncode(o), s, headers: {'content-type': 'application/json; charset=utf-8'});

const _p = '/businesses/b1/products/p1';

class _Api {
  _Api({this.analysis, this.analyzeError});
  final Map<String, dynamic>? analysis;
  final String? analyzeError;
  final posts = <http.Request>[];
  late final client = MockClient((req) async {
    final path = req.url.path;
    if (req.method == 'GET') {
      final v = <String, Object>{
        '$_p/sources': {'product_id': 'p1', 'data_revision': 1, 'sources': {for (final k in ['ulasan', 'transaksi', 'stok', 'pasokan', 'pemakaian']) k: {'status': 'belum ada', 'count': 0, 'unanalysed': 0}}, 'release': null},
        '$_p/release': {'product_id': 'p1', 'released': true, 'release': {'version_no': 1, 'version_id': 'v1', 'released_on': '2026-11-01', 'how': 'ditandai'}},
        '$_p/review-links': {'links': []},
        '$_p/reviews': {'total': 0, 'reviews': []},
        '$_p/themes': {'period': null, 'unique_total': 0, 'unanalysed_in_period': 0, 'priorities': [], 'hypotheses': [], 'origins': [], 'analysis': null, 'provider': {'available': false, 'reason': 'x'}},
        '$_p/pos': {'connected': false, 'status_label': 'x', 'source': null, 'last_sync': null},
      }[path];
      return v == null ? _json({'message': 'x'}, 404) : _json(v);
    }
    posts.add(req);
    if (path.endsWith('/imports/analyze')) {
      return analyzeError != null ? _json({'message': analyzeError}, 422) : _json(analysis!);
    }
    if (path.endsWith('/imports/preview')) {
      return _json({'kind': 'transaksi', 'total': 2, 'accepted': 2, 'duplicate': 0, 'rejected': 0, 'truncated': false, 'rows': [
        {'row': 2, 'status': 'diterima', 'reason': null, 'interpreted': {'tanggal': '2026-11-28', 'jumlah': '7'}},
        {'row': 3, 'status': 'diterima', 'reason': null, 'interpreted': {'tanggal': '2026-11-29', 'jumlah': '9'}},
      ]});
    }
    if (path.endsWith('/imports/confirm')) return _json({'accepted': 2, 'written': true});
    if (path.endsWith('/datasets/preview') || path.endsWith('/datasets/confirm')) {
      return _json({
        'valid': 1040, 'rejected': 1, 'rejected_rows': [{'row': 9, 'reason': 'Harga kosong'}], 'transactions_created': 0, 'origin': 'Data Aktual', 'already_saved': false,
        'analysis': {
          'rows': 1040, 'notes': ['Tren penjualan harian belum dapat dihitung: dataset ini tidak punya tanggal dan jumlah unit terjual aktual.', 'estimasi_demand adalah perkiraan di berkas, bukan unit terjual.'],
          'distribution': {'harga': {'n': 1040, 'min': 2500.0, 'median': 9000.0, 'max': 18000.0, 'mean': 9100.0}, 'margin': {'n': 1040, 'min': 0.2, 'median': 0.6, 'max': 0.9, 'mean': 0.6}},
          'segments': [{'target': 'kampus', 'count': 260, 'harga_median': 9000.0, 'margin_median': 0.6}],
          'top_margin': [{'row': 5, 'bisnis': 'Es Teh Jumbo', 'harga': 8000.0, 'biaya': 1000.0, 'margin': 0.88}], 'bottom_margin': [{'row': 6, 'bisnis': 'Kopi', 'harga': 8000.0, 'biaya': 6000.0, 'margin': 0.25}],
          'price_position': {'comparable': false, 'reason': 'Tidak ditampilkan: dataset tidak memuat usaha atau produk yang sama dengan \'Keripik\', jadi harganya tidak sebanding.'},
        },
      });
    }
    return _json({'message': 'x'}, 404);
  });
  Iterable<http.Request> get previews => posts.where((r) => r.url.path.endsWith('/imports/preview'));
  Iterable<http.Request> get confirms => posts.where((r) => r.url.path.endsWith('/imports/confirm'));
  Iterable<http.Request> get dsConfirms => posts.where((r) => r.url.path.endsWith('/datasets/confirm'));
}

PickedFile _csv(String text, {String name = 'berkas.csv'}) {
  final b = Uint8List.fromList(utf8.encode(text));
  return PickedFile(name, b.length, () async => b);
}

Future<void> _open(WidgetTester t, _Api m, PickedFile f) async {
  t.view.physicalSize = const Size(390, 2400);
  t.view.devicePixelRatio = 1;
  addTearDown(t.view.reset);
  final a = AppState(api: ApiClient(client: m.client, baseUrl: 'http://t'), store: MemoryStore())..api.token = 't';
  a.business = Business('b1', 'Toko Uji', 1, 1, plan: 'pro');
  a.businesses = [a.business!];
  a.products = [Product('p1', 1, ProductVersion(productId: 'p1', versionNo: 1, stage: 'Sudah dijual', name: 'Keripik', description: 'd', industry: 'F&B', price: '10000.00', unit: 'per bungkus', target: 't', variants: []))];
  await t.pumpWidget(AppScope(state: a, child: MaterialApp(navigatorKey: rootNavigatorKey, theme: buildTheme(), home: ConnectDataScreen(productId: 'p1', picker: () async => f))));
  await _settle(t);
  await t.tap(find.text('Unggah CSV').first);
  await _settle(t);
}

Future<void> _settle(WidgetTester t) async {
  for (var i = 0; i < 6; i++) {
    await t.pump(const Duration(milliseconds: 60));
  }
}

void main() {
  testWidgets('kolom ambigu dipilih lewat dropdown (tanpa unggah ulang), lalu konfirmasi memakai pemetaan itu', (t) async {
    final cols = [
      {'key': 'tanggal', 'name': 'Tanggal', 'type': 'tanggal', 'filled': 2, 'distinct': 2, 'samples': ['2026-11-28']},
      {'key': 'jumlah_pesanan', 'name': 'Jumlah Pesanan', 'type': 'angka', 'filled': 2, 'distinct': 2, 'samples': ['10', '12']},
      {'key': 'unit_terjual', 'name': 'Unit Terjual', 'type': 'angka', 'filled': 2, 'distinct': 2, 'samples': ['7', '9']},
    ];
    final tx = analysisJson()['uses']['transaksi'] as Map<String, dynamic>;
    final m = _Api(analysis: analysisJson(columns: cols, uses: {
      'transaksi': {
        ...tx,
        'ok': false,
        'reason': 'Pilih kolom untuk jumlah terjual (unit).',
        'mapping': {'tanggal': 'tanggal'},
        'ambiguous': [{'role': 'jumlah', 'columns': ['jumlah_pesanan', 'unit_terjual']}],
      },
    }));
    await _open(t, m, _csv('Tanggal,Jumlah Pesanan,Unit Terjual\n2026-11-28,10,7\n2026-11-29,12,9'));
    expect(find.textContaining('Berkas dibaca: 3 baris, 3 kolom'), findsOneWidget);
    expect(find.textContaining('"Jumlah Pesanan" (contoh 10, 12) atau "Unit Terjual" (contoh 7, 9)'), findsOneWidget);
    expect(m.previews, isEmpty); // ambiguous: nothing is checked or saved until the owner chooses
    expect(find.text('Simpan 2 baris'), findsNothing);
    await t.ensureVisible(find.byKey(const Key('map-unit_terjual')));
    await t.tap(find.byKey(const Key('map-unit_terjual')));
    await _settle(t);
    await t.tap(find.text('Jumlah terjual (unit)').last);
    await _settle(t);
    expect(m.posts.where((r) => r.url.path.endsWith('/analyze')).length, 1); // the file was read once, not re-uploaded
    expect(m.previews.length, 1);
    expect(jsonDecode(m.previews.single.url.queryParameters['mapping']!), {'tanggal': 'tanggal', 'unit_terjual': 'jumlah'});
    expect(find.text('Simpan 2 baris'), findsOneWidget);
    await t.tap(find.text('Simpan 2 baris'));
    await _settle(t);
    expect(m.confirms.length, 1);
    expect(jsonDecode(m.confirms.single.url.queryParameters['mapping']!), {'tanggal': 'tanggal', 'unit_terjual': 'jumlah'});
  });

  testWidgets('dua kolom dengan peran sama: pesan jelas dan pratinjau tidak dijalankan', (t) async {
    final cols = [
      {'key': 'tanggal', 'name': 'tanggal', 'type': 'tanggal', 'filled': 2, 'distinct': 2, 'samples': ['2026-11-28']},
      {'key': 'jumlah', 'name': 'jumlah', 'type': 'angka', 'filled': 2, 'distinct': 2, 'samples': ['7']},
      {'key': 'qty', 'name': 'qty', 'type': 'angka', 'filled': 2, 'distinct': 2, 'samples': ['9']},
    ];
    final m = _Api(analysis: analysisJson(columns: cols));
    await _open(t, m, _csv('tanggal,jumlah,qty\n2026-11-28,7,9'));
    final before = m.previews.length;
    await t.ensureVisible(find.byKey(const Key('map-qty')));
    await t.tap(find.byKey(const Key('map-qty')));
    await _settle(t);
    await t.tap(find.text('Jumlah terjual (unit)').last);
    await _settle(t);
    expect(find.textContaining('Dua kolom memakai peran yang sama'), findsOneWidget);
    expect(m.previews.length, before);
    expect(find.text('Simpan 2 baris'), findsNothing);
  });

  testWidgets('kegunaan dataset: analisis tampil, 0 transaksi, simpan sebagai dataset', (t) async {
    final dsUse = {
      'label': 'Dataset usaha: analisis harga, biaya, laba, margin', 'ok': true, 'reason': 'Kolom wajib terbaca.', 'mapping': {'harga': 'harga', 'biaya': 'biaya'}, 'sources': {}, 'ambiguous': [],
      'roles': [{'id': 'harga', 'label': 'Harga jual'}, {'id': 'biaya', 'label': 'Biaya per unit'}],
    };
    final tx = {...(analysisJson()['uses']['transaksi'] as Map<String, dynamic>), 'ok': false, 'reason': 'Kolom tanggal belum ditemukan.', 'mapping': <String, String>{}};
    final cols = [
      {'key': 'harga', 'name': 'harga', 'type': 'angka', 'filled': 3, 'distinct': 3, 'samples': ['6037']},
      {'key': 'biaya', 'name': 'biaya', 'type': 'angka', 'filled': 3, 'distinct': 3, 'samples': ['1051']},
    ];
    final m = _Api(analysis: analysisJson(recommended: 'dataset', columns: cols, uses: {'dataset': dsUse, 'transaksi': tx, 'stok': tx}));
    await _open(t, m, _csv('harga,biaya\n6037,1051'));
    expect(find.textContaining('Dataset usaha: 1040 baris valid'), findsOneWidget);
    expect(find.textContaining('0 transaksi dibuat'), findsWidgets);
    expect(find.textContaining('Tren penjualan harian belum dapat dihitung'), findsOneWidget);
    expect(find.textContaining('bukan unit terjual'), findsOneWidget);
    expect(find.textContaining('tidak sebanding'), findsOneWidget);
    expect(find.textContaining('Baris 9: Harga kosong'), findsOneWidget);
    expect(find.text('Simpan 2 baris'), findsNothing);
    await t.ensureVisible(find.text('Simpan dataset'));
    await t.tap(find.text('Simpan dataset'));
    await _settle(t);
    expect(m.dsConfirms.length, 1);
    expect(m.confirms, isEmpty); // not a sales import
    expect(jsonDecode(m.dsConfirms.single.url.queryParameters['mapping']!), {'harga': 'harga', 'biaya': 'biaya'});
    expect(find.textContaining('0 transaksi dibuat'), findsOneWidget); // snackbar
  });

  testWidgets('galat pembacaan berkas terbaca di layar 390 dan tidak menyimpan apa pun', (t) async {
    final m = _Api(analyzeError: 'Berkas tidak berisi baris judul kolom. Baris pertama harus memuat nama kolom.');
    await _open(t, m, _csv(',,\n1,2'));
    expect(t.takeException(), isNull);
    expect(find.textContaining('Berkas tidak berisi baris judul kolom'), findsOneWidget);
    expect(find.textContaining('Belum ada yang tersimpan'), findsOneWidget);
    expect(m.previews, isEmpty);
    expect(m.confirms, isEmpty);
  });
}
