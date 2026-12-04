import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';
import 'package:sidekick_app/core/api.dart';
import 'package:sidekick_app/core/app_state.dart';
import 'package:sidekick_app/core/models.dart';
import 'package:sidekick_app/core/nav.dart';
import 'package:sidekick_app/core/postrelease.dart';
import 'package:sidekick_app/core/storage.dart';
import 'package:sidekick_app/core/theme.dart';
import 'package:sidekick_app/screens/connect.dart';
import 'package:sidekick_app/screens/ready.dart';
import 'package:sidekick_app/screens/reviews.dart';
import 'package:sidekick_app/ui/mascot.dart';

http.Response _json(Object o, [int s = 200]) =>
    http.Response(jsonEncode(o), s, headers: {'content-type': 'application/json; charset=utf-8'});

const _p = '/businesses/b1/products/p1';

Map<String, dynamic> _src({int reviews = 0, int unanalysed = 0, int tx = 0}) => {
      'product_id': 'p1', 'data_revision': 1,
      'sources': {
        'ulasan': {'status': reviews > 0 ? 'ada' : 'belum ada', 'count': reviews, 'analysed': reviews - unanalysed, 'unanalysed': unanalysed, 'first': reviews > 0 ? '2026-11-01' : null, 'last': reviews > 0 ? '2026-11-30' : null},
        'transaksi': {'status': tx > 0 ? 'ada' : 'belum ada', 'count': tx},
        'stok': {'status': 'belum ada', 'count': 0},
        'pasokan': {'status': 'belum ada', 'count': 0},
        'pemakaian': {'status': 'belum ada', 'count': 0},
      },
      'release': null,
    };

class Api {
  Api({int reviews = 0, int unanalysed = 0, int tx = 0, this.analyzeStatus = 503}) {
    gets['$_p/sources'] = _src(reviews: reviews, unanalysed: unanalysed, tx: tx);
    gets['$_p/release'] = {'product_id': 'p1', 'released': true, 'release': {'version_no': 1, 'version_id': 'v1', 'released_on': '2026-11-01', 'how': 'ditandai'}};
    gets['$_p/review-links'] = {'links': []};
    gets['$_p/reviews'] = {'total': reviews, 'reviews': [for (var i = 0; i < reviews; i++) {'review_id': 'r$i', 'source': 'marketplace', 'origin': 'Data Aktual'}]};
    gets['$_p/themes'] = {
      'period': ['2026-11-01', '2026-11-30'], 'unique_total': 0, 'unanalysed_in_period': unanalysed, 'priorities': [], 'hypotheses': [],
      'origins': reviews > 0 ? ['Data Aktual'] : [], 'analysis': null, 'provider': {'available': false, 'reason': 'x'},
    };
  }
  final gets = <String, Object>{};
  final int analyzeStatus;
  final posts = <http.Request>[];
  late final client = MockClient((req) async {
    final path = req.url.path;
    if (req.method == 'GET') {
      final v = gets[path];
      return v == null ? _json({'message': 'x'}, 404) : _json(v);
    }
    posts.add(req);
    if (path.endsWith('/reviews/analyze')) return _json({'message': 'Layanan AI belum dikonfigurasi.', 'code': 'provider_unavailable'}, analyzeStatus);
    if (path.endsWith('/imports/preview')) {
      return _json({'kind': 'ulasan', 'total': 3, 'accepted': 2, 'duplicate': 0, 'rejected': 1, 'truncated': false, 'rows': [
        {'row': 2, 'status': 'diterima', 'reason': null, 'interpreted': {'tanggal': '2026-12-01', 'sumber': 'marketplace'}},
        {'row': 3, 'status': 'ditolak', 'reason': 'Tanggal tidak dapat dibaca'},
        {'row': 4, 'status': 'diterima', 'reason': null, 'interpreted': {'tanggal': '2026-12-02', 'sumber': 'formulir'}},
      ]});
    }
    if (path.endsWith('/review-links')) return _json({'link_id': 'l1', 'url': 'http://x/f/abc', 'created_at': '2026-12-03T05:00:00+00:00'}, 201);
    if (path.endsWith('/imports/confirm')) return _json({'accepted': 2, 'written': true});
    return _json({'message': 'x'}, 404);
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

Widget _host(AppState s, Widget home) =>
    AppScope(state: s, child: MaterialApp(navigatorKey: rootNavigatorKey, theme: buildTheme(), home: home));

void _size(WidgetTester t) {
  t.view.physicalSize = const Size(390, 5000);
  t.view.devicePixelRatio = 1;
  addTearDown(t.view.reset);
}

Future<void> _settle(WidgetTester t) async {
  for (var i = 0; i < 5; i++) {
    await t.pump(const Duration(milliseconds: 60));
  }
}

void main() {
  testWidgets('01.7 per-source status comes from the API', (t) async {
    _size(t);
    await t.pumpWidget(_host(_app(Api(reviews: 12, tx: 0)), const ConnectDataScreen(productId: 'p1')));
    await _settle(t);
    expect(find.text('Terunggah 12 baris'), findsOneWidget);
    expect(find.text('Belum ada'), findsNWidgets(2)); // penjualan + dataset usaha (stok opsional, tersembunyi)
    expect(find.text('Analisis Sekarang'), findsOneWidget);
  });

  testWidgets('01.7 nothing connected: Analisis Sekarang disabled with a reason', (t) async {
    _size(t);
    await t.pumpWidget(_host(_app(Api()), const ConnectDataScreen(productId: 'p1')));
    await _settle(t);
    expect(find.text('Belum ada'), findsNWidgets(3));
    expect(tester(t, 'Analisis Sekarang').onPressed, isNull);
    expect(find.textContaining('salah satu sumber'), findsOneWidget);
  });

  testWidgets('03.2 analysis 503: honest message, reviews stay, no themes invented', (t) async {
    _size(t);
    await t.pumpWidget(_host(_app(Api(reviews: 4, unanalysed: 4)), const PostReleaseScreen(productId: 'p1')));
    await _settle(t);
    expect(find.text('Keripik'), findsOneWidget);
    expect(find.textContaining('Sumber: marketplace 4'), findsOneWidget);
    await t.tap(find.text('Analisis Ulasan'));
    await _settle(t);
    expect(find.textContaining('Layanan analisis belum dikonfigurasi'), findsOneWidget);
    expect(find.textContaining('4 ulasan belum dianalisis'), findsWidgets);
    expect(find.text('Prioritas perbaikan'), findsNothing);
  });

  testWidgets('03.2 without reviews: how to collect, Penjualan tab is the real screen (T6b-2)', (t) async {
    _size(t);
    await t.pumpWidget(_host(_app(Api()), const PostReleaseScreen(productId: 'p1')));
    await _settle(t);
    expect(find.text('Belum ada ulasan'), findsOneWidget);
    expect(find.textContaining('Unggah CSV'), findsOneWidget);
    await t.tap(find.text('Prediksi'));
    await _settle(t);
    expect(find.textContaining('segera hadir'), findsNothing);
  });

  testWidgets('U5 01.8 entrance: Kiki fades in and gestures once on entering', (t) async {
    _size(t);
    final app = _app(Api(reviews: 12));
    await t.runAsync(() => postCtl(app, 'p1').load());
    await t.pumpWidget(_host(app, const ReadyScreen(productId: 'p1')));
    expect(t.widget<Opacity>(find.descendant(of: find.byType(Mascot), matching: find.byType(Opacity))).opacity, lessThan(.2));
    await t.pump(const Duration(milliseconds: 100));
    expect(t.binding.transientCallbackCount, greaterThan(0));
    await t.pump(const Duration(milliseconds: 600));
    expect(t.binding.transientCallbackCount, 0);
  });

  testWidgets('U4a 01.8 Semua Siap: names the connected sources, one main action opens the analysis', (t) async {
    _size(t);
    final app = _app(Api(reviews: 12));
    await t.runAsync(() => postCtl(app, 'p1').load()); // 01.7 has loaded it before 01.8 opens
    await t.pumpWidget(_host(app, const ReadyScreen(productId: 'p1')));
    await _settle(t);
    expect(find.text('Semua siap!'), findsOneWidget);
    expect(t.widget<Mascot>(find.byType(Mascot)).state, MascotState.success); // happy pose
    expect(t.widget<Opacity>(find.descendant(of: find.byType(Mascot), matching: find.byType(Opacity))).opacity, 1); // entrance already finished, not replayed by _settle's rebuilds
    expect(find.text('Data terhubung'), findsOneWidget);
    expect(find.textContaining('ulasan untuk Keripik di Toko Uji'), findsOneWidget); // only what is connected
    expect(find.textContaining('stok'), findsNothing);
    expect(find.byType(FilledButton), findsOneWidget); // one primary action
    await t.tap(find.text('Buka Analisis'));
    await t.pump(const Duration(seconds: 1)); // route transition
    await _settle(t);
    expect(find.byType(PostReleaseScreen), findsOneWidget);
  });
}

FilledButton tester(WidgetTester t, String label) => t.widget<FilledButton>(find.ancestor(of: find.text(label), matching: find.byType(FilledButton)).first);
