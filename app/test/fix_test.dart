import 'dart:async';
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
import 'package:sidekick_app/screens/profile.dart';

http.Response _json(Object o, [int s = 200]) =>
    http.Response(jsonEncode(o), s, headers: {'content-type': 'application/json; charset=utf-8'});

Map<String, dynamic> _ver(int n, {String name = 'Pouch', List<Map<String, dynamic>> variants = const []}) => {
      'version_id': 'v$n', 'version_no': n, 'product_id': 'p1', 'business_id': 'b1', 'stage': 'Prarilis',
      'name': name, 'description': 'Saku kabel', 'industry': 'Ritel/D2C', 'price': '45000.00',
      'currency': 'IDR', 'unit': 'per buah', 'target': 'Komuter', 'variants': variants,
    };
Map<String, dynamic> _prod(int n, {String name = 'Pouch', List<Map<String, dynamic>> variants = const []}) =>
    {'product_id': 'p1', 'business_id': 'b1', 'version_count': n, 'latest_version': _ver(n, name: name, variants: variants)};

class Fake {
  final calls = <http.Request>[];
  Map<String, dynamic>? draft;
  Completer<void>? gate;

  /// status for POST/PUT of the product; 0 = success
  int writeStatus = 0;
  Map<String, dynamic> writeError = {'message': 'galat'};
  bool listFails = false;
  Map<String, dynamic> latest = _prod(1);
  late final client = MockClient((req) async {
    calls.add(req);
    final path = req.url.path;
    if (path.endsWith('/product-draft')) return req.method == 'GET' ? _json({'data': draft}) : _json({'saved': true});
    if (req.method == 'POST' && path.endsWith('/products')) {
      await gate?.future;
      if (writeStatus != 0) return _json(writeError, writeStatus);
      return _json(_prod(1), 201);
    }
    if (req.method == 'PUT' && path == '/businesses/b1/products/p1') {
      await gate?.future;
      if (writeStatus != 0) return _json(writeError, writeStatus);
      return _json(_prod(2, name: 'Pouch v2'));
    }
    if (path == '/businesses/b1/products/p1') {
      await gate?.future;
      return _json(latest);
    }
    if (path.endsWith('/products')) return listFails ? _json({'message': 'boom'}, 500) : _json({'products': [latest]});
    if (path == '/businesses/b1') return _json({'business_id': 'b1', 'name': 'U', 'product_count': 1, 'product_limit': 1});
    return _json({'message': 'x'}, 404);
  });
  Iterable<http.Request> get posts => calls.where((r) => r.method == 'POST' && r.url.path.endsWith('/products'));
  Iterable<http.Request> get puts => calls.where((r) => r.method == 'PUT' && r.url.path == '/businesses/b1/products/p1');
}

AppState _signedIn(Fake f) {
  final s = AppState(api: ApiClient(client: f.client, baseUrl: 'http://t'), store: MemoryStore())..api.token = 't';
  s.business = Business('b1', 'U', 0, 1);
  s.ownerName = 'Pemilik';
  s.email = 'p@contoh.id';
  return s;
}

void _phone(WidgetTester t) {
  t.view.physicalSize = const Size(780, 3600);
  t.view.devicePixelRatio = 2;
  addTearDown(t.view.reset);
}

Widget _host(AppState s, Widget home) =>
    AppScope(state: s, child: MaterialApp(navigatorKey: rootNavigatorKey, theme: buildTheme(), home: home));

Future<void> _type(WidgetTester t, String key, String text) async {
  await t.ensureVisible(find.byKey(Key(key)));
  await t.enterText(find.byKey(Key(key)), text);
}

Future<void> _fillValid(WidgetTester t) async {
  await _type(t, 'f-name', 'Pouch kabel lipat');
  await _type(t, 'f-desc', 'Pouch saku untuk kabel');
  await t.ensureVisible(find.text('Ritel/D2C'));
  await t.tap(find.text('Ritel/D2C'));
  await _type(t, 'f-price', '45.000');
  await _type(t, 'f-unit', 'per buah');
  await _type(t, 'f-target', 'Pekerja komuter');
}

Future<void> _tapSave(WidgetTester t, String label) async {
  await t.ensureVisible(find.text(label));
  await t.tap(find.text(label));
  await t.pumpAndSettle();
}

Future<void> _openEdit(WidgetTester t, Fake f, AppState s) async {
  _phone(t);
  await t.pumpWidget(_host(
      s,
      Scaffold(
          body: Builder(
              builder: (c) => TextButton(
                  onPressed: () => Navigator.of(c).push(MaterialPageRoute(
                      builder: (_) => ProfileScreen(stage: stageIdea, product: Product.fromJson(f.latest)))),
                  child: const Text('buka'))))));
  await t.tap(find.text('buka'));
  await t.pumpAndSettle();
}

void main() {
  testWidgets('F1 idempotency_mismatch: says earlier product saved, offers revision, keeps current input', (t) async {
    _phone(t);
    final f = Fake()
      ..writeStatus = 409
      ..writeError = {'message': 'x', 'code': 'idempotency_mismatch', 'product_id': 'p1'};
    await t.pumpWidget(_host(_signedIn(f), const ProfileScreen(stage: stageIdea)));
    await t.pumpAndSettle();
    await _fillValid(t);
    await _tapSave(t, 'Simpan dan Lanjut');
    expect(find.textContaining('sudah tersimpan'), findsOneWidget);
    await t.ensureVisible(find.text('Buka untuk revisi'));
    await t.tap(find.text('Buka untuk revisi'));
    await t.pumpAndSettle();
    expect(find.text('Revisi Produk'), findsOneWidget);
    expect(find.widgetWithText(TextField, 'Pouch kabel lipat'), findsOneWidget, reason: 'current input kept');
  });

  testWidgets('F2 5xx keeps the idempotency key, definitive 4xx renews it', (t) async {
    _phone(t);
    final f = Fake()..writeStatus = 500;
    await t.pumpWidget(_host(_signedIn(f), const ProfileScreen(stage: stageIdea)));
    await t.pumpAndSettle();
    await _fillValid(t);
    await _tapSave(t, 'Simpan dan Lanjut');
    await _tapSave(t, 'Simpan dan Lanjut');
    final k = f.posts.map((r) => r.headers['Idempotency-Key']).toList();
    expect(k.length, 2);
    expect(k[0], k[1], reason: '5xx is ambiguous: same key');
    f.writeStatus = 422;
    await _tapSave(t, 'Simpan dan Lanjut');
    await _tapSave(t, 'Simpan dan Lanjut');
    final k2 = f.posts.map((r) => r.headers['Idempotency-Key']).toList();
    expect(k2[2], k2[1], reason: 'first 422 used the kept key');
    expect(k2[3], isNot(k2[2]), reason: 'definitive refusal renews the key');
  });

  testWidgets('F3 saved but refresh fails: still success, version from response, no client draft clear', (t) async {
    final f = Fake()..listFails = true;
    final s = _signedIn(f);
    await _openEdit(t, f, s);
    await _tapSave(t, 'Simpan sebagai versi 2');
    expect(find.text('Revisi Produk'), findsNothing);
    expect(find.textContaining('Versi 2 tersimpan'), findsOneWidget);
    expect(f.puts.length, 1);
    expect(
        f.calls.where((r) => r.method == 'PUT' && r.url.path.endsWith('/product-draft')).where((r) => r.body.contains('"data":{}')),
        isEmpty);
  });

  testWidgets('F3b create saved but refresh fails: not shown as failed', (t) async {
    _phone(t);
    final f = Fake()..listFails = true;
    await t.pumpWidget(_host(_signedIn(f), const ProfileScreen(stage: stageIdea)));
    await t.pumpAndSettle();
    await _fillValid(t);
    await _tapSave(t, 'Simpan dan Lanjut');
    expect(find.text('Perbandingan Pesaing'), findsWidgets);
    expect(f.posts.length, 1);
  });

  testWidgets('F4 offline banner does not claim a draft was saved', (t) async {
    _phone(t);
    final dead = AppState(
        api: ApiClient(client: MockClient((_) async => throw http.ClientException('x')), baseUrl: 'http://t'),
        store: MemoryStore())
      ..api.token = 't'
      ..business = Business('b1', 'U', 0, 1);
    await t.pumpWidget(_host(dead, const ProfileScreen(stage: stageIdea)));
    await t.pumpAndSettle();
    await _fillValid(t);
    await _tapSave(t, 'Simpan dan Lanjut');
    expect(find.textContaining('Tidak dapat terhubung'), findsOneWidget);
    expect(find.textContaining('draf tersimpan'), findsNothing);
  });

  testWidgets('F5 draft based on v1 while latest is v2: user chooses, nothing silently overwritten', (t) async {
    final f = Fake()
      ..latest = _prod(2, name: 'Pouch v2')
      ..draft = {
        'name': 'Draf dari v1', 'base_version': 1, 'description': 'd', 'industry': 'F&B',
        'price': '1', 'unit': 'u', 'target': 't', 'variants': []
      };
    await _openEdit(t, f, _signedIn(f));
    expect(find.widgetWithText(TextField, 'Pouch v2'), findsOneWidget, reason: 'latest shown until the user chooses');
    expect(find.textContaining('versi 1'), findsWidgets);
    await t.ensureVisible(find.text('Pakai draf'));
    await t.tap(find.text('Pakai draf'));
    await t.pumpAndSettle();
    expect(find.widgetWithText(TextField, 'Draf dari v1'), findsOneWidget);
    expect(find.text('Pakai draf'), findsNothing);
  });

  testWidgets('F6 editing keeps variant price and unit', (t) async {
    final f = Fake()
      ..latest = _prod(1, variants: [
        {'name': 'Hitam', 'price': '50000.00', 'unit': 'per set'},
        {'name': 'Biru', 'price': null, 'unit': null},
      ]);
    await _openEdit(t, f, _signedIn(f));
    await _tapSave(t, 'Simpan sebagai versi 2');
    final body = jsonDecode(f.puts.single.body) as Map<String, dynamic>;
    expect(body['variants'], [
      {'name': 'Hitam', 'price': '50000.00', 'unit': 'per set'},
      {'name': 'Biru', 'price': null, 'unit': null},
    ]);
  });

  testWidgets('F7 reloadLatest after the screen is gone does not throw', (t) async {
    _phone(t);
    final f = Fake()
      ..writeStatus = 409
      ..writeError = {'message': 'usang', 'code': 'stale_version', 'latest_version_no': 2};
    final s = _signedIn(f);
    await t.pumpWidget(_host(
        s,
        Builder(
            builder: (c) => TextButton(
                onPressed: () => Navigator.of(c).push(MaterialPageRoute(
                    builder: (_) => ProfileScreen(stage: stageIdea, product: Product.fromJson(f.latest)))),
                child: const Text('buka')))));
    await t.tap(find.text('buka'));
    await t.pumpAndSettle();
    await _tapSave(t, 'Simpan sebagai versi 2');
    f.gate = Completer<void>();
    await t.ensureVisible(find.text('Muat versi terbaru'));
    await t.tap(find.text('Muat versi terbaru'));
    await t.pump();
    rootNavigatorKey.currentState!.pop();
    await t.pumpAndSettle();
    f.gate!.complete();
    await t.pumpAndSettle();
    expect(t.takeException(), isNull);
  });

  testWidgets('F7b logout clears owner name, email and product state', (t) async {
    final f = Fake();
    final s = _signedIn(f)..activeProductId = 'p1';
    await s.logout();
    expect(s.ownerName, isNull);
    expect(s.email, isNull);
    expect(s.business, isNull);
    expect(s.activeProductId, isNull);
  });

  testWidgets('F10 stale_version 409 banner: shown, then Muat versi terbaru loads v2', (t) async {
    _phone(t);
    final f = Fake()
      ..writeStatus = 409
      ..writeError = {
        'message': 'Versi dasar sudah usang. Muat versi terbaru lalu ulangi perubahan.',
        'code': 'stale_version',
        'latest_version_no': 2
      };
    await _openEdit(t, f, _signedIn(f));
    await _tapSave(t, 'Simpan sebagai versi 2');
    expect(find.textContaining('Versi dasar sudah usang'), findsOneWidget);
    f.latest = _prod(2, name: 'Pouch v2');
    await t.ensureVisible(find.text('Muat versi terbaru'));
    await t.tap(find.text('Muat versi terbaru'));
    await t.pumpAndSettle();
    expect(find.widgetWithText(TextField, 'Pouch v2'), findsOneWidget);
    expect(find.text('Simpan sebagai versi 3'), findsOneWidget);
  });
}
