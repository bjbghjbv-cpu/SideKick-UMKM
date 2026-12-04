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
import 'package:sidekick_app/screens/account.dart';
import 'package:sidekick_app/screens/daily.dart';
import 'package:sidekick_app/screens/reviews.dart';

http.Response _json(Object o, [int s = 200]) =>
    http.Response(jsonEncode(o), s, headers: {'content-type': 'application/json; charset=utf-8'});

const _p = '/businesses/b1/products/p1';

class Fake {
  Fake({this.invitations = const [], this.partners = const [], this.mentees = const [], this.sent = const [], this.quota});
  List<Map<String, dynamic>> invitations, partners, mentees, sent;
  Map<String, dynamic>? quota;
  final reqs = <http.Request>[];
  late final client = MockClient((req) async {
    reqs.add(req);
    final p = req.url.path;
    if (req.method == 'POST' && p.endsWith('/accept')) {
      partners = [{'id': 'l1', 'status': 'aktif', 'partner_name': 'Bu Mentor'}];
      invitations = [];
      return _json({'id': 'l1', 'status': 'aktif'});
    }
    if (req.method == 'POST' && p.endsWith('/revoke')) {
      partners = [];
      return _json({'id': 'l1', 'status': 'dicabut'});
    }
    if (req.method == 'POST' && p == '/partner/invitations') {
      sent = [{'id': 'i9', 'status': 'diundang', 'invited_email': (jsonDecode(req.body) as Map)['email']}];
      return _json(sent.first, 201);
    }
    if (p == '/me/partner-invitations') return _json({'invitations': invitations});
    if (p == '/businesses/b1/partners') return _json({'partners': partners});
    if (p == '/partner/invitations') return _json({'invitations': sent});
    if (p == '/partner/mentees') return _json({'mentees': mentees, 'note': 'x'});
    if (p == '/businesses/b1/chat-quota') {
      return _json(quota ?? {'limit': 10, 'used': 7, 'remaining': 3, 'reset_at': '2026-12-04T00:00:00+07:00', 'timezone': 'Asia/Jakarta'});
    }
    if (p == '$_p/sources') {
      return _json({'product_id': 'p1', 'data_revision': 1, 'sources': {'ulasan': {'status': 'ada', 'count': 4, 'analysed': 0, 'unanalysed': 4}, 'transaksi': {'count': 0}, 'stok': {'count': 0}, 'pasokan': {'count': 0}, 'pemakaian': {'count': 0}}, 'release': null});
    }
    if (p == '$_p/release') return _json({'product_id': 'p1', 'released': true, 'release': null});
    if (p == '$_p/review-links') return _json({'links': []});
    if (p == '$_p/reviews') return _json({'total': 4, 'reviews': [for (var i = 0; i < 4; i++) {'review_id': 'r$i', 'source': 'marketplace', 'origin': 'Data Aktual'}]});
    if (p == '$_p/themes') {
      return _json({'period': ['2026-11-01', '2026-11-30'], 'unique_total': 0, 'unanalysed_in_period': 4, 'priorities': [], 'hypotheses': [], 'origins': ['Data Aktual'], 'analysis': null, 'provider': {'available': false, 'reason': 'x'}});
    }
    if (p == '/businesses/b1/daily-summary') return _json({'date': '2026-12-03', 'actions': [], 'next': null});
    return _json({'message': 'x'}, 404);
  });
}

AppState _app(Fake f, {String plan = 'gratis', bool tester = false}) {
  final a = AppState(api: ApiClient(client: f.client, baseUrl: 'http://t'), store: MemoryStore())..api.token = 't';
  a.business = Business('b1', 'Toko Uji', 1, plan == 'gratis' ? 1 : null, plan: plan, tester: tester);
  a.businesses = [a.business!];
  a.email = 'o@x.id';
  a.products = [
    Product('p1', 1, ProductVersion(productId: 'p1', versionNo: 1, stage: 'Sudah dijual', name: 'Keripik', description: 'd', industry: 'F&B', price: '10000.00', unit: 'per bungkus', target: 't', variants: []))
  ];
  return a;
}

Widget _host(AppState s, Widget home) => AppScope(state: s, child: MaterialApp(navigatorKey: rootNavigatorKey, theme: buildTheme(), home: home));

void _size(WidgetTester t, [double w = 390]) {
  t.view.physicalSize = Size(w, 2400);
  t.view.devicePixelRatio = 1;
  addTearDown(t.view.reset);
}

Future<void> _settle(WidgetTester t) async {
  for (var i = 0; i < 6; i++) {
    await t.pump(const Duration(milliseconds: 60));
  }
}

void main() {
  testWidgets('Gratis: Analisis Ulasan diganti penjelasan Fitur Pro, ulasan tetap terbaca, tanpa permintaan analisis', (t) async {
    _size(t);
    final f = Fake();
    await t.pumpWidget(_host(_app(f), const PostReleaseScreen(productId: 'p1')));
    await _settle(t);
    expect(find.byKey(const Key('pro-lock')), findsWidgets);
    expect(find.textContaining('Fitur Pro: Analisis ulasan'), findsOneWidget);
    expect(find.textContaining('tetap tersimpan'), findsWidgets);
    expect(find.text('Analisis Ulasan'), findsNothing);
    expect(f.reqs.where((r) => r.url.path.endsWith('/reviews/analyze')), isEmpty);
  });

  testWidgets('Pro: tombol Analisis Ulasan tersedia', (t) async {
    _size(t);
    await t.pumpWidget(_host(_app(Fake(), plan: 'pro'), const PostReleaseScreen(productId: 'p1')));
    await _settle(t);
    expect(find.text('Analisis Ulasan'), findsOneWidget);
    expect(find.byKey(const Key('pro-lock')), findsNothing);
  });

  testWidgets('Gratis: kartu Ringkasan Harian menjelaskan Fitur Pro dan tidak memanggil daily-summary', (t) async {
    _size(t);
    final f = Fake();
    await t.pumpWidget(_host(_app(f), const Scaffold(body: SingleChildScrollView(child: DailySummaryCard()))));
    await _settle(t);
    expect(find.textContaining('Fitur Pro: Ringkasan Harian'), findsOneWidget);
    expect(f.reqs.where((r) => r.url.path.endsWith('/daily-summary')), isEmpty);
  });

  testWidgets('akun Gratis penguji: paket, hak penguji, kuota dengan waktu reset', (t) async {
    _size(t);
    await t.pumpWidget(_host(_app(Fake(), tester: true), const AccountScreen()));
    await _settle(t);
    expect(find.text('Paket Gratis'), findsOneWidget);
    expect(find.text('Fitur Pro terkunci'), findsOneWidget);
    expect(find.text('Hak penguji hackathon: 5 persona'), findsOneWidget);
    expect(find.textContaining('Sisa 3 dari 10 pertanyaan hari ini. Reset 4/12 00.00'), findsOneWidget);
    expect(find.text('Kirim undangan'), findsNothing); // not a mentor account
  });

  testWidgets('kuota habis menampilkan waktu reset', (t) async {
    _size(t);
    final f = Fake(quota: {'limit': 10, 'used': 10, 'remaining': 0, 'reset_at': '2026-12-04T00:00:00+07:00', 'timezone': 'Asia/Jakarta'});
    await t.pumpWidget(_host(_app(f), const AccountScreen()));
    await _settle(t);
    expect(find.textContaining('habis. Reset 4/12 00.00'), findsOneWidget);
  });

  testWidgets('pemilik: terima undangan lalu cabut izin; pendamping tidak lagi terdaftar', (t) async {
    _size(t);
    final f = Fake(invitations: [{'id': 'l1', 'status': 'diundang', 'partner_name': 'Bu Mentor'}]);
    await t.pumpWidget(_host(_app(f, plan: 'pro'), const AccountScreen()));
    await _settle(t);
    expect(find.text('Undangan dari Bu Mentor'), findsOneWidget);
    await t.tap(find.text('Beri izin'));
    await _settle(t);
    expect(f.reqs.any((r) => r.method == 'POST' && r.url.path == '/businesses/b1/partners/l1/accept'), isTrue);
    expect(find.text('Izin aktif: Bu Mentor'), findsOneWidget);
    await t.tap(find.text('Cabut izin Bu Mentor'));
    await _settle(t);
    expect(f.reqs.any((r) => r.url.path == '/businesses/b1/partners/l1/revoke'), isTrue);
    expect(find.text('Izin aktif: Bu Mentor'), findsNothing);
    expect(find.textContaining('Belum ada undangan atau izin'), findsOneWidget);
  });

  testWidgets('pendamping Kemitraan: undang lewat email dan baca laporan ringkas tanpa teks ulasan', (t) async {
    _size(t, 1440);
    final f = Fake(mentees: [
      {'link_id': 'l7', 'business_name': 'Usaha Binaan', 'products': [
        {'name': 'Sup labu', 'stage': 'Sudah dijual', 'version_no': 2, 'review_count': 12, 'reviews_unanalysed': 3, 'sales_days': 30, 'last_sale_on': '2026-12-02', 'persona_analysis_status': null, 'persona_analysis_at': null}
      ]},
    ]);
    await t.pumpWidget(_host(_app(f, plan: 'kemitraan'), const AccountScreen()));
    await _settle(t);
    expect(find.text('Paket Kemitraan'), findsOneWidget);
    expect(find.textContaining('Sup labu (versi 2, Sudah dijual): 12 ulasan (3 belum dianalisis), 30 hari penjualan, terakhir 2026-12-02, analisis persona belum dijalankan.'), findsOneWidget);
    await t.enterText(find.byKey(const ValueKey('f-invite-email')), 'pemilik@contoh.id');
    await t.tap(find.text('Kirim undangan'));
    await _settle(t);
    final post = f.reqs.firstWhere((r) => r.method == 'POST' && r.url.path == '/partner/invitations');
    expect(jsonDecode(post.body), {'email': 'pemilik@contoh.id'});
    expect(find.text('pemilik@contoh.id'), findsOneWidget);
    expect(find.textContaining('Menunggu izin pemilik'), findsOneWidget);
  });
}
