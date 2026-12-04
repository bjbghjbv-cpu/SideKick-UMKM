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
import 'package:sidekick_app/core/postrelease.dart';
import 'package:sidekick_app/screens/pos.dart';

http.Response _json(Object o, [int s = 200]) =>
    http.Response(jsonEncode(o), s, headers: {'content-type': 'application/json; charset=utf-8'});

const _p = '/businesses/b1/products/p1';
const _label = 'Adapter lokal (simulasi), bukan koneksi vendor';

Map<String, dynamic> _src() => {
      'product_id': 'p1', 'data_revision': 1,
      'sources': {
        for (final k in ['ulasan', 'transaksi', 'stok', 'pasokan', 'pemakaian']) k: {'status': 'belum ada', 'count': 0},
      },
      'release': null,
    };

Map<String, dynamic> _pos({bool connected = true}) => connected
    ? {
        'connected': true, 'status_label': _label,
        'source': {'source_id': 's1', 'kind': 'csv_generik', 'label': null, 'has_credential': true},
        'last_sync': {'sync_id': 'x', 'status': 'berhasil', 'attempts': 2, 'accepted': 3, 'duplicate': 0, 'rejected': 0, 'error': null, 'transient': false},
      }
    : {'connected': false, 'status_label': _label, 'source': null, 'last_sync': null};

const _recon = {
  'kind': 'csv_generik', 'matched': false, 'rejected_rows': 0, 'status_label': _label,
  'days': [
    {'date': '2026-12-01', 'pos': {'count': 3, 'value': '50000'}, 'stored': {'count': 1, 'value': '20000'}, 'diff_count': 2, 'diff_value': '30000',
     'reasons': [{'reason': 'hilang', 'count': 1, 'value': '10000'}, {'reason': 'duplikat_ditolak', 'count': 1, 'value': '20000'}]},
    {'date': '2026-12-02', 'pos': {'count': 1, 'value': '20000'}, 'stored': {'count': 1, 'value': '20000'}, 'diff_count': 0, 'diff_value': '0', 'reasons': []},
  ],
};

class _Api {
  _Api({bool connected = true}) {
    gets['$_p/sources'] = _src();
    gets['$_p/release'] = {'product_id': 'p1', 'released': true, 'release': {'version_no': 1, 'version_id': 'v1', 'released_on': '2026-11-01', 'how': 'awal'}};
    gets['$_p/review-links'] = {'links': []};
    gets['$_p/reviews'] = {'total': 0, 'reviews': []};
    gets['$_p/themes'] = {'period': null, 'unique_total': 0, 'unanalysed_in_period': 0, 'priorities': [], 'hypotheses': [], 'origins': [], 'analysis': null, 'provider': {'available': false, 'reason': 'x'}};
    gets['$_p/pos'] = _pos(connected: connected);
    gets['$_p/pos/reconciliation'] = _recon;
  }
  final gets = <String, Object>{};
  final calls = <String>[];
  Object? lastBody;
  late final client = MockClient((req) async {
    calls.add('${req.method} ${req.url.path}');
    if (req.method == 'GET') {
      final v = gets[req.url.path];
      return v == null ? _json({'message': 'x'}, 404) : _json(v);
    }
    lastBody = req.body;
    if (req.url.path.endsWith('/pos/sync')) {
      (gets['$_p/pos'] as Map)['last_sync'] = {'status': 'berhasil', 'attempts': 1, 'accepted': 0, 'duplicate': 3, 'rejected': 0, 'error': null};
    }
    if (req.url.path.endsWith('/pos/sync')) return _json({'sync_id': 'n', 'status': 'berhasil', 'attempts': 1, 'accepted': 0, 'duplicate': 3, 'rejected': 0});
    if (req.url.path.endsWith('/pos')) {
      gets['$_p/pos'] = _pos();
      return _json(_pos());
    }
    return _json({'message': 'x'}, 404);
  });
}

AppState _app(_Api m) {
  final a = AppState(api: ApiClient(client: m.client, baseUrl: 'http://t'), store: MemoryStore())..api.token = 't';
  a.business = Business('b1', 'Toko Uji', 1, 1, plan: 'pro');
  a.businesses = [a.business!];
  a.products = [
    Product('p1', 1, ProductVersion(productId: 'p1', versionNo: 1, stage: 'Sudah dijual', name: 'Keripik', description: 'd', industry: 'F&B', price: '10000.00', unit: 'per bungkus', target: 't', variants: []))
  ];
  return a;
}

Future<void> _open(WidgetTester t, _Api m) async {
  t.view.physicalSize = const Size(780, 2400);
  t.view.devicePixelRatio = 2;
  addTearDown(t.view.reset);
  // the kasir card is no longer on 01.7; its full form is still the same widget, exercised directly
  final app = _app(m);
  final ctl = postCtl(app, 'p1');
  await ctl.load();
  await t.pumpWidget(AppScope(state: app, child: MaterialApp(navigatorKey: rootNavigatorKey, theme: buildTheme(), home: Scaffold(body: ListView(children: [PosCard(ctl: ctl)])))));
  await t.pumpAndSettle();
}

void main() {
  testWidgets('Kartu Kasir: status jujur, sinkron terakhir dan tidak ada token di layar', (t) async {
    await _open(t, _Api());
    expect(find.text('Kasir'), findsOneWidget);
    expect(find.text(_label), findsOneWidget);
    expect(find.textContaining('Berhasil'), findsWidgets);
    expect(find.textContaining('percobaan 2'), findsOneWidget);
    expect(find.textContaining('tok-'), findsNothing);
  });

  testWidgets('belum terhubung: tombol hubungkan, tanpa sinkron', (t) async {
    await _open(t, _Api(connected: false));
    expect(find.text(_label), findsOneWidget);
    expect(find.text('Belum terhubung'), findsOneWidget);
    expect(find.text('Hubungkan ekspor CSV kasir'), findsOneWidget);
    expect(find.text('Sinkronkan'), findsNothing);
  });

  testWidgets('Sinkronkan memanggil API dan menampilkan hasil duplikat tanpa menambah', (t) async {
    final m = _Api();
    await _open(t, m);
    await t.tap(find.text('Sinkronkan'));
    await t.pumpAndSettle();
    expect(m.calls, contains('POST $_p/pos/sync'));
    expect(find.textContaining('0 diterima, 3 duplikat'), findsOneWidget);
  });

  testWidgets('03.3 kartu rekonsiliasi: selisih per hari dengan alasan', (t) async {
    await _open(t, _Api());
    await t.tap(find.text('Cek rekonsiliasi'));
    await t.pumpAndSettle();
    expect(find.text('Selisih di 1 hari'), findsOneWidget);
    expect(find.textContaining('2026-12-01'), findsOneWidget);
    expect(find.textContaining('Hilang di aplikasi'), findsOneWidget);
    expect(find.textContaining('Duplikat ditolak'), findsOneWidget);
    expect(find.textContaining('Rp30.000'), findsOneWidget);
  });
}
