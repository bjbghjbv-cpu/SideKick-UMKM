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
import 'package:sidekick_app/ui/mascot.dart';

import 's2_support.dart';

http.Response _json(Object o, [int s = 200]) => http.Response(jsonEncode(o), s, headers: {'content-type': 'application/json; charset=utf-8'});

const _p = '/businesses/b1/products/p1';

class _Api {
  final posts = <http.Request>[];
  late final client = MockClient((req) async {
    final path = req.url.path;
    if (req.method == 'GET') {
      final v = <String, Object>{
        '$_p/sources': {
          'product_id': 'p1', 'data_revision': 1,
          'sources': {for (final k in ['ulasan', 'transaksi', 'stok', 'pasokan', 'pemakaian']) k: {'status': 'belum ada', 'count': 0, 'unanalysed': 0}},
          'release': null,
        },
        '$_p/release': {'product_id': 'p1', 'released': true, 'release': {'version_no': 1, 'version_id': 'v1', 'released_on': '2026-11-01', 'how': 'ditandai'}},
        '$_p/review-links': {'links': []},
        '$_p/reviews': {'total': 0, 'reviews': []},
        '$_p/themes': {'period': null, 'unique_total': 0, 'unanalysed_in_period': 0, 'priorities': [], 'hypotheses': [], 'origins': [], 'analysis': null, 'provider': {'available': false, 'reason': 'x'}},
        '$_p/pos': {'connected': false, 'status_label': 'x', 'source': null, 'last_sync': null},
      }[path];
      return v == null ? _json({'message': 'x'}, 404) : _json(v);
    }
    posts.add(req);
    if (path.endsWith('/imports/analyze')) return _json(analysisJson());
    if (path.endsWith('/imports/preview')) {
      return _json({'kind': 'transaksi', 'total': 3, 'accepted': 2, 'duplicate': 0, 'rejected': 1, 'truncated': false, 'rows': [
        {'row': 2, 'status': 'diterima', 'reason': null, 'interpreted': {'tanggal': '2026-12-01', 'jumlah': '3'}},
        {'row': 3, 'status': 'ditolak', 'reason': 'Tanggal tidak dapat dibaca'},
        {'row': 4, 'status': 'diterima', 'reason': null, 'interpreted': {'tanggal': '2026-12-02', 'jumlah': '4'}},
      ]});
    }
    if (path.endsWith('/imports/confirm')) return _json({'accepted': 2, 'written': true});
    return _json({'message': 'x'}, 404);
  });
  Iterable<http.Request> get confirms => posts.where((r) => r.url.path.endsWith('/confirm'));
  Iterable<http.Request> get analyses => posts.where((r) => r.url.path.endsWith('/analyze'));
  Iterable<http.Request> get previews => posts.where((r) => r.url.path.endsWith('/preview'));
}

class _Picker {
  _Picker(this.file);
  PickedFile? file;
  int calls = 0;
  Future<PickedFile?> call() async {
    calls++;
    return file;
  }
}

PickedFile _csv(String text, {String name = 'penjualan.csv'}) {
  final b = Uint8List.fromList(utf8.encode(text));
  return PickedFile(name, b.length, () async => b);
}

Future<void> _open(WidgetTester t, _Api m, _Picker pk) async {
  t.view.physicalSize = const Size(390, 2400);
  t.view.devicePixelRatio = 1;
  addTearDown(t.view.reset);
  final a = AppState(api: ApiClient(client: m.client, baseUrl: 'http://t'), store: MemoryStore())..api.token = 't';
  a.business = Business('b1', 'Toko Uji', 1, 1, plan: 'pro');
  a.businesses = [a.business!];
  a.products = [Product('p1', 1, ProductVersion(productId: 'p1', versionNo: 1, stage: 'Sudah dijual', name: 'Keripik', description: 'd', industry: 'F&B', price: '10000.00', unit: 'per bungkus', target: 't', variants: []))];
  await t.pumpWidget(AppScope(state: a, child: MaterialApp(navigatorKey: rootNavigatorKey, theme: buildTheme(), home: ConnectDataScreen(productId: 'p1', picker: pk.call))));
  for (var i = 0; i < 5; i++) {
    await t.pump(const Duration(milliseconds: 60));
  }
}

Future<void> _settle(WidgetTester t) async {
  for (var i = 0; i < 6; i++) {
    await t.pump(const Duration(milliseconds: 60));
  }
}

void main() {
  const csvText = 'tanggal,jumlah\n2026-12-01,3\nbesok,x\n2026-12-02,4';

  testWidgets('Unggah CSV pada kartu penjualan langsung memanggil pemilih berkas', (t) async {
    final pk = _Picker(null);
    await _open(t, _Api(), pk);
    expect(find.text('Unggah CSV'), findsNWidgets(3)); // penjualan, ulasan, dataset usaha (stok pindah ke "Lainnya")
    expect(find.text('Isi manual'), findsOneWidget); // penjualan
    expect(find.text('Tambah ulasan'), findsOneWidget);
    await t.tap(find.text('Unggah CSV').first);
    await _settle(t);
    expect(pk.calls, 1);
  });

  testWidgets('menutup pemilih tanpa berkas: tidak ada lembar dan tidak ada request', (t) async {
    final m = _Api();
    await _open(t, m, _Picker(null));
    await t.tap(find.text('Unggah CSV').first);
    await _settle(t);
    expect(find.text('Periksa dulu'), findsNothing);
    expect(find.textContaining('Pratinjau'), findsNothing);
    expect(m.posts, isEmpty);
  });

  testWidgets('berkas terpilih: pratinjau memuat nama berkas, jumlah baris, baris keliru; belum menyimpan', (t) async {
    final m = _Api();
    await _open(t, m, _Picker(_csv(csvText)));
    await t.tap(find.text('Unggah CSV').first);
    await _settle(t);
    expect(find.textContaining('penjualan.csv'), findsWidgets);
    expect(find.textContaining('dari 3 baris'), findsOneWidget);
    expect(find.textContaining('Baris 3 (ditolak): Tanggal tidak dapat dibaca'), findsOneWidget);
    expect(find.text('Simpan 2 baris'), findsOneWidget);
    expect(m.analyses.length, 1);
    expect(m.previews.length, 1);
    expect(m.previews.single.headers['content-type'], startsWith('text/csv'));
    expect(m.previews.single.body, csvText);
    expect(jsonDecode(m.previews.single.url.queryParameters['mapping']!), {'tanggal': 'tanggal', 'jumlah': 'jumlah'});
    expect(m.confirms, isEmpty);
    expect(find.byKey(const Key('import-saved')), findsNothing, reason: 'choosing a file / opening the preview is not a celebration');
    expect([for (final k in t.widgetList<Mascot>(find.byType(Mascot))) k.state], isNot(contains(MascotState.success)));
  });

  testWidgets('Batal pratinjau tidak mengirim konfirmasi', (t) async {
    final m = _Api();
    await _open(t, m, _Picker(_csv(csvText)));
    await t.tap(find.text('Unggah CSV').first);
    await _settle(t);
    await t.tap(find.text('Batal'));
    await _settle(t);
    expect(find.text('Simpan 2 baris'), findsNothing);
    expect(m.confirms, isEmpty);
  });

  testWidgets('konfirmasi = tepat satu POST confirm dengan isi yang dipratinjau', (t) async {
    final m = _Api();
    await _open(t, m, _Picker(_csv(csvText)));
    await t.tap(find.text('Unggah CSV').first);
    await _settle(t);
    await t.tap(find.text('Simpan 2 baris'));
    await _settle(t);
    expect(m.confirms.length, 1);
    final saved = find.byKey(const Key('import-saved'));
    expect(saved, findsOneWidget);
    expect(t.widget<Mascot>(find.descendant(of: saved, matching: find.byType(Mascot))).state, MascotState.success); // only after the backend confirmed
    expect(m.confirms.single.body, csvText);
    expect(m.confirms.single.url.queryParameters['kind'], 'transaksi');
    expect(jsonDecode(m.confirms.single.url.queryParameters['mapping']!), {'tanggal': 'tanggal', 'jumlah': 'jumlah'});
  });

  testWidgets('berkas lebih dari 2 MB ditolak di klien tanpa request', (t) async {
    final m = _Api();
    final big = Uint8List(2000001);
    await _open(t, m, _Picker(PickedFile('besar.csv', big.length, () async => big)));
    await t.tap(find.text('Unggah CSV').first);
    await _settle(t);
    expect(find.textContaining('maksimal 2 MB'), findsOneWidget);
    expect(m.posts, isEmpty);
  });

  testWidgets('berkas kosong: pesan jelas tanpa request', (t) async {
    final m = _Api();
    await _open(t, m, _Picker(_csv('')));
    await t.tap(find.text('Unggah CSV').first);
    await _settle(t);
    expect(find.textContaining('Berkas kosong'), findsOneWidget);
    expect(m.posts, isEmpty);
  });

  testWidgets('Isi manual penjualan: pratinjau lalu satu POST confirm berisi rows JSON', (t) async {
    final m = _Api();
    await _open(t, m, _Picker(null));
    await t.tap(find.text('Isi manual').first);
    await _settle(t);
    await t.enterText(find.byKey(const ValueKey('manual-tanggal')), '2026-12-02');
    await t.enterText(find.byKey(const ValueKey('manual-jumlah')), '4');
    await t.enterText(find.byKey(const ValueKey('manual-harga')), '10000');
    await t.tap(find.text('Periksa dulu'));
    await _settle(t);
    expect(m.confirms, isEmpty);
    final row = (jsonDecode(m.previews.single.body)['rows'] as List).single as Map;
    expect(row['tanggal'], '2026-12-02');
    expect(row['jumlah'], '4');
    expect(row['harga_satuan'], '10000');
    await t.tap(find.text('Simpan 2 baris'));
    await _settle(t);
    expect(m.confirms.length, 1);
    expect(m.confirms.single.url.queryParameters['kind'], 'transaksi');
    expect(jsonDecode(m.confirms.single.body)['rows'], isNotEmpty);
  });

  testWidgets('Isi manual stok memakai kind stok dan kolom jumlah', (t) async {
    final m = _Api();
    await _open(t, m, _Picker(null));
    await t.tap(find.text('Lainnya (opsional)'));
    await _settle(t);
    await t.tap(find.text('Isi manual').last);
    await _settle(t);
    await t.enterText(find.byKey(const ValueKey('manual-jumlah')), '25');
    await t.tap(find.text('Periksa dulu'));
    await _settle(t);
    expect(m.previews.single.url.queryParameters['kind'], 'stok');
    expect((jsonDecode(m.previews.single.body)['rows'] as List).single['jumlah'], '25');
    expect(find.byKey(const ValueKey('manual-harga')), findsNothing);
  });

  testWidgets('Tambah ulasan tetap form manual; Unggah CSV ulasan memakai pemilih yang sama', (t) async {
    final m = _Api();
    final pk = _Picker(null);
    await _open(t, m, pk);
    await t.tap(find.text('Tambah ulasan'));
    await _settle(t);
    expect(find.text('Isi ulasan'), findsOneWidget);
    expect(pk.calls, 0);
  });

  testWidgets('01.7 tidak lagi memuat kartu Kasir, tautan formulir, atau tempel CSV', (t) async {
    await _open(t, _Api(), _Picker(null));
    for (final s in ['Kasir', 'Hubungkan ekspor CSV kasir', 'Tautan formulir ulasan', 'Buat tautan baru', 'Tempel CSV']) {
      expect(find.text(s), findsNothing, reason: s);
    }
    expect(find.text('Riwayat penjualan'), findsOneWidget);
    expect(find.text('Stok per varian'), findsNothing); // V4: opsional, di bawah "Lainnya"
    expect(find.text('Lainnya (opsional)'), findsOneWidget);
    expect(find.text('Ulasan pelanggan'), findsOneWidget);
  });
}
