// ignore_for_file: curly_braces_in_flow_control_structures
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
import 'package:sidekick_app/screens/analysis.dart';
import 'package:sidekick_app/screens/profile.dart';

http.Response _json(Object o, [int s = 200]) =>
    http.Response(jsonEncode(o), s, headers: {'content-type': 'application/json; charset=utf-8'});

Map<String, dynamic> _verJson({String? region}) => {
      'version_id': 'v1', 'version_no': 1, 'product_id': 'p1', 'stage': 'Prarilis', 'name': 'Pouch kabel lipat',
      'description': 'd', 'industry': 'Ritel/D2C', 'price': '45000.00', 'currency': 'IDR', 'unit': 'per buah',
      'target': 't', 'region': region, 'variants': [],
    };

Map<String, dynamic> _offer(String biz, {String kind = 'langsung', Object? price = '90000', List<Map<String, dynamic>>? claims, String origin = 'Simulasi AI'}) => {
      'evidence_id': 'e-$biz', 'name': biz, 'business_name': biz, 'product_name': 'Produk $biz', 'kind': kind,
      'relevance_reason': 'Pembeli komuter membandingkan $biz sebelum membeli.', 'url': 'https://$biz.example/p',
      'urls': ['https://$biz.example/p'], 'checked_at': '2026-11-20T09:00:00+07:00', 'accessed_at': '2026-11-20T09:00:00+07:00',
      'origin': origin, 'origin_price': price, 'price_label': price == null ? 'Harga belum tersedia' : null,
      'size': price == null ? null : '1', 'unit': price == null ? null : 'buah', 'normalized_price': price == null ? null : '90000.00',
      'normalized_unit': 'buah', 'included': price != null, 'exclusion_reason': price == null ? 'Harga belum tersedia' : null,
      'location': {'text': 'Jakarta'}, 'region_match': false, 'note': 'Lokasi di luar wilayah Bandung: dihitung pengganti.',
      'claims': claims ?? [
        {'field': 'fitur', 'text': 'Muat 3 kabel', 'quote': 'Muat tiga kabel sekaligus', 'url': 'https://$biz.example/p', 'status': 'didukung', 'reason': null},
        {'field': 'klaim', 'text': 'Paling awet sedunia', 'quote': 'x', 'url': 'https://$biz.example/p', 'status': 'dihapus', 'reason': 'Kutipan tidak ada di halaman'},
      ],
    };

class Srv {
  Map<String, dynamic> comps;
  String runStatus = 'selesai';
  final posts = <String>[];
  final bodies = <Map>[];
  Srv(this.comps);
  late final client = MockClient((req) async {
    final path = req.url.path;
    const base = '/businesses/b1/products/p1/versions/1';
    if (req.method == 'GET') {
      if (path == '/businesses/b1/products/p1/versions') return _json({'versions': [_verJson()]});
      if (path == '$base/analysis-run') {
        return _json({'run_id': 'r1', 'status': runStatus, 'mode': 'live', 'steps': [{'step': 'riset', 'status': runStatus == 'selesai' ? 'selesai' : 'gagal', 'detail': 'x'}],
          'completed_steps': 1, 'total_steps': 7, 'failure_reason': null, 'can_retry': runStatus != 'selesai', 'is_current': true});
      }
      if (path == '$base/competitors') return _json(comps);
      if (path == '$base/reactions') return _json({'personas': [], 'origins': [], 'counts': {'total_persona': 0}});
      if (path == '/businesses/b1/refs/pesaing/e-Toko A') return _json({});
      if (path.startsWith('/businesses/b1/refs/pesaing/')) {
        return _json({'label': 'Penawaran pesaing', 'origin': 'Simulasi AI', 'text': 'fitur: Muat tiga kabel sekaligus', 'date': '2026-11-20', 'product_id': 'p1', 'version_id': 'v1',
          'url': 'https://toko-a.example/p', 'urls': ['https://toko-a.example/p']});
      }
      if (path == '/businesses/b1/product-draft') return _json({'data': null});
    } else {
      posts.add(path);
      bodies.add(req.body.isEmpty ? {} : jsonDecode(req.body) as Map);
      if (path.endsWith('/expand-research')) return _json({'run_id': 'r1', 'status': 'berjalan', 'mode': 'live', 'steps': [], 'completed_steps': 0, 'total_steps': 7, 'can_retry': false, 'is_current': true}, 202);
      if (path.endsWith('/retry')) return _json({'run_id': 'r1', 'status': 'berjalan', 'mode': 'live', 'steps': [], 'completed_steps': 0, 'total_steps': 7, 'can_retry': false, 'is_current': true}, 202);
      if (path.endsWith('/products')) return _json({'product_id': 'p1', 'version_count': 1, 'latest_version': _verJson(region: 'Bandung')}, 201);
    }
    return _json({'message': 'x'}, 404);
  });
}

Map<String, dynamic> _comps(List<Map<String, dynamic>> offers, {String status = 'found', String? msg, String? suggestion}) => {
      'offers': offers, 'research_status': status, 'research_message': msg, 'suggestion': suggestion, 'rejected': [],
      'summary': {'text': '${offers.length} pesaing terverifikasi.', 'price': 'Harga Anda lebih murah dari 1 pembanding sepadan.'},
      'product': {'price': '45000.00', 'unit': 'per buah', 'normalized_price': '45000.00', 'normalized_unit': 'buah', 'region': 'Bandung'},
      'comparison': null, 'limits': null, 'research_failed': status.endsWith('failed'),
    };

AppState _app(Srv s) {
  final a = AppState(api: ApiClient(client: s.client, baseUrl: 'http://t'), store: MemoryStore())..api.token = 't';
  a.business = Business('b1', 'Usaha Uji', 1, 1);
  a.businesses = [a.business!];
  a.products = [Product.fromJson({'product_id': 'p1', 'business_id': 'b1', 'version_count': 1, 'latest_version': _verJson(region: 'Bandung')})];
  return a;
}

void _size(WidgetTester t, double w, double h) {
  t.view.physicalSize = Size(w, h);
  t.view.devicePixelRatio = 1;
  addTearDown(t.view.reset);
}

Widget _host(AppState s, Widget home) => AppScope(
    state: s, child: MaterialApp(navigatorKey: rootNavigatorKey, theme: buildTheme(), home: home));

Future<void> _settle(WidgetTester t) async {
  await t.pump();
  await t.pump(const Duration(milliseconds: 50));
  await t.pump(const Duration(milliseconds: 50));
}

void main() {
  testWidgets('found: full card with business, product, kind text, reason, price, date, region note, source link', (t) async {
    _size(t, 390, 3000);
    await t.pumpWidget(_host(_app(Srv(_comps([_offer('Toko A'), _offer('Toko B', kind: 'pengganti')]))), const CompetitorScreen()));
    await _settle(t);
    expect(find.text('Toko A'), findsOneWidget);
    expect(find.text('Produk Toko A'), findsOneWidget);
    expect(find.text('Langsung'), findsOneWidget);
    expect(find.text('Pengganti'), findsOneWidget);
    expect(find.textContaining('Pembeli komuter membandingkan Toko A'), findsOneWidget);
    expect(find.textContaining('Diperiksa 2026-11-20'), findsWidgets);
    expect(find.textContaining('Lokasi di luar wilayah Bandung'), findsWidgets);
    expect(find.byWidgetPredicate((w) => w is Semantics && w.properties.label == 'Buka sumber Toko A'), findsOneWidget);
    expect(find.byWidgetPredicate((w) => w is Semantics && w.properties.label == 'Buka sumber Toko B'), findsOneWidget);
    expect(find.textContaining('Harga Anda lebih murah dari 1 pembanding sepadan'), findsOneWidget);
  });

  testWidgets('null price: label shown, excluded from summary, count of offers without price named', (t) async {
    _size(t, 390, 3000);
    await t.pumpWidget(_host(_app(Srv(_comps([_offer('Toko A'), _offer('Toko C', price: null)]))), const CompetitorScreen()));
    await _settle(t);
    expect(find.text('Harga belum tersedia'), findsWidgets);
    expect(find.textContaining('1 pesaing tanpa harga terverifikasi tidak dihitung'), findsOneWidget);
  });

  testWidgets('removed claim is not shown as fact; Critic count opens the reason', (t) async {
    _size(t, 390, 3000);
    await t.pumpWidget(_host(_app(Srv(_comps([_offer('Toko A')]))), const CompetitorScreen()));
    await _settle(t);
    expect(find.textContaining('Muat tiga kabel sekaligus'), findsOneWidget);
    expect(find.textContaining('Paling awet sedunia'), findsNothing);
    expect(find.text('1 klaim dihapus Critic'), findsOneWidget);
    await t.tap(find.text('1 klaim dihapus Critic'));
    await _settle(t);
    expect(find.textContaining('Kutipan tidak ada di halaman'), findsOneWidget);
    expect(find.textContaining('Tidak dipakai sebagai fakta'), findsOneWidget);
  });

  testWidgets('none_verified: honest message, suggestion, clarify opens revision with region field', (t) async {
    _size(t, 390, 3000);
    await t.pumpWidget(_host(_app(Srv(_comps([], status: 'none_verified', msg: 'Belum menemukan pesaing yang dapat diverifikasi.', suggestion: 'Perjelas kategori dan lokasi.'))), const CompetitorScreen()));
    await _settle(t);
    expect(find.textContaining('Belum menemukan pesaing yang dapat diverifikasi'), findsWidgets);
    expect(find.text('Perjelas kategori dan lokasi.'), findsOneWidget);
    expect(find.text('Lihat tanggapan persona'), findsOneWidget);
    await t.ensureVisible(find.text('Perjelas kategori/lokasi'));
    await t.tap(find.text('Perjelas kategori/lokasi'));
    await t.pumpAndSettle();
    expect(find.byKey(const Key('f-region')), findsOneWidget);
    expect(find.widgetWithText(TextField, 'Bandung'), findsOneWidget);
  });

  testWidgets('fetch_failed: cause + "Ulangi riset pesaing" calls retry', (t) async {
    _size(t, 390, 3000);
    final s = Srv(_comps([], status: 'fetch_failed', msg: 'Halaman pesaing tidak dapat diambil.'))..runStatus = 'sebagian';
    await t.pumpWidget(_host(_app(s), const CompetitorScreen()));
    await _settle(t);
    expect(find.textContaining('Halaman pesaing tidak dapat diambil'), findsWidgets);
    expect(find.text('Lihat tanggapan persona'), findsOneWidget); // personas stay reachable
    await t.ensureVisible(find.text('Ulangi riset pesaing'));
    await t.tap(find.text('Ulangi riset pesaing'));
    await _settle(t);
    expect(s.posts.where((p) => p.endsWith('/retry')).length, 1);
    expect(s.bodies.last.containsKey('persona_id'), isFalse);
  });

  testWidgets('02.1: region typed, sent on create and kept in the draft', (t) async {
    _size(t, 390, 3600);
    final s = Srv(_comps([]));
    await t.pumpWidget(_host(_app(s), const ProfileScreen(stage: stageIdea)));
    await t.pumpAndSettle();
    expect(find.textContaining('Wilayah pasar'), findsOneWidget);
    Future<void> type(String k, String v) async {
      await t.ensureVisible(find.byKey(Key(k)));
      await t.enterText(find.byKey(Key(k)), v);
    }
    await type('f-name', 'Pouch kabel lipat');
    await type('f-desc', 'Saku kabel');
    await t.ensureVisible(find.text('Ritel/D2C'));
    await t.tap(find.text('Ritel/D2C'));
    await type('f-price', '45000');
    await type('f-unit', 'per buah');
    await type('f-target', 'Komuter');
    await type('f-region', 'Bandung');
    await t.pump(const Duration(seconds: 1));
    await t.ensureVisible(find.text('Simpan dan Lanjut'));
    await t.tap(find.text('Simpan dan Lanjut'));
    await t.pumpAndSettle();
    final create = s.bodies.lastWhere((b) => b.containsKey('unit') && b.containsKey('currency'));
    expect(create['region'], 'Bandung');
    final draft = s.bodies.where((b) => b['data'] is Map && (b['data'] as Map).containsKey('name')).toList();
    expect((draft.first['data'] as Map)['region'], 'Bandung');
  });

  testWidgets('U1: scope labels name the three card categories; no distance is shown', (t) async {
    _size(t, 390, 4000);
    Map<String, dynamic> sc(String biz, String scope, String label) => {..._offer(biz), 'scope': scope, 'scope_label': label};
    await t.pumpWidget(_host(_app(Srv(_comps([
      sc('Toko A', 'langsung', 'Pesaing langsung'),
      sc('Toko B', 'alternatif', 'Alternatif di area yang sama'),
      sc('Toko C', 'luas', 'Pembanding dari area lebih luas'),
    ]))), const CompetitorScreen()));
    await _settle(t);
    expect(find.text('Pesaing langsung'), findsOneWidget);
    expect(find.text('Alternatif di area yang sama'), findsOneWidget);
    expect(find.text('Pembanding dari area lebih luas'), findsOneWidget);
    expect(find.textContaining(RegExp(r'\d\s?km')), findsNothing);
  });

  Map<String, dynamic> empty({String scope = 'area', bool expand = true}) => {
        ..._comps([], status: 'none_verified',
            msg: 'Belum menemukan pesaing yang dapat diverifikasi untuk es krim yoghurt di Alam Sutera.',
            suggestion: 'Perluas area pencarian ke wilayah sekitar.'),
        'can_expand': expand,
        'search': {'area': 'Alam Sutera, Tangerang Selatan', 'category': 'es krim yoghurt', 'scope': scope},
      };

  testWidgets('U1: empty result names area + category and "Perluas area pencarian" calls expand-research', (t) async {
    _size(t, 390, 3000);
    final s = Srv(empty());
    await t.pumpWidget(_host(_app(s), const CompetitorScreen()));
    await _settle(t);
    expect(find.textContaining('es krim yoghurt di Alam Sutera'), findsWidgets);
    expect(find.textContaining('Area dicari: Alam Sutera, Tangerang Selatan'), findsOneWidget);
    await t.ensureVisible(find.text('Perluas area pencarian'));
    await t.tap(find.text('Perluas area pencarian'));
    await _settle(t);
    expect(s.posts.where((p) => p == '/businesses/b1/analysis-runs/r1/expand-research').length, 1);
    expect(s.posts.where((p) => p.endsWith('/retry')).length, 0);
  });

  testWidgets('U1: after widening there is no second "Perluas" and the wide scope is stated', (t) async {
    _size(t, 390, 3000);
    await t.pumpWidget(_host(_app(Srv(empty(scope: 'wide', expand: false))), const CompetitorScreen()));
    await _settle(t);
    expect(find.text('Perluas area pencarian'), findsNothing);
    expect(find.textContaining('Sudah diperluas ke wilayah sekitar'), findsOneWidget);
  });
}
