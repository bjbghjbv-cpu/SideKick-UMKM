import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';
import 'package:sidekick_app/core/api.dart';
import 'package:sidekick_app/core/app_state.dart';
import 'package:sidekick_app/core/notify.dart';
import 'package:sidekick_app/core/storage.dart';
import 'package:sidekick_app/main.dart';
import 'package:sidekick_app/screens/readiness.dart';
import 'package:sidekick_app/screens/reviews.dart';

http.Response _json(Object o, [int s = 200]) =>
    http.Response(jsonEncode(o), s, headers: {'content-type': 'application/json; charset=utf-8'});

Map<String, dynamic> _pv(String id, String name) => {
      'product_id': id, 'version_no': 1, 'stage': 'Sudah dijual', 'name': name, 'description': 'd', 'industry': 'F&B',
      'price': '32000.00', 'unit': 'per kemasan', 'target': 't', 'variants': [],
    };

Map<String, dynamic> _act(String id, String pid, String pname, String title, {String target = 'ulasan', String kind = 'ulasan', Map<String, dynamic>? decision, List<String> origins = const ['Data Aktual']}) => {
      'id': id, 'kind': kind, 'subject_id': 's', 'product_id': pid, 'product_name': pname, 'version_id': 'v-$pid', 'version_no': 1,
      'title': title, 'reason': 'Alasan untuk $title.', 'origins': origins, 'refs': [{'type': 'ulasan', 'id': 'r-$pid'}],
      'target': target, 'review': {'status': 'Hitungan tersimpan'}, 'period': null, 'decision': decision,
    };

class Fake {
  Fake({List<Map<String, dynamic>>? actions, this.next, this.notifications = false, this.noProducts = false})
      : actions = actions ?? [
          _act('ulasan:a', 'p1', 'Sup labu', 'Perbaiki keluhan "segel"'),
          _act('ulasan:b', 'p2', 'Sup jagung', 'Perbaiki keluhan "harga"', origins: const ['Data Aktual', 'Asumsi pemilik']),
        ];
  List<Map<String, dynamic>> actions;
  Map<String, dynamic>? next;
  bool notifications, noProducts;
  final reqs = <http.Request>[];
  late final client = MockClient((req) async {
    reqs.add(req);
    final p = req.url.path;
    if (req.method == 'PUT' && p == '/me/preferences') return _json({'notifications_enabled': true});
    if (req.method == 'POST' && p.endsWith('/decision')) {
      final b = jsonDecode(req.body) as Map<String, dynamic>;
      final id = p.split('/')[4];
      actions = [for (final a in actions) a['id'] == id ? {...a, 'decision': {'decision': b['decision'], 'note': b['note'], 'decided_at': 'x'}} : a];
      return _json({'decision_id': 'd1', 'action_id': id}, 201);
    }
    if (p == '/me') {
      return _json({'user': {'user_id': 'u', 'email': 'o@x.id', 'owner_name': 'Sari Wulandari', 'notifications_enabled': notifications},
          'businesses': [{'business_id': 'b1', 'name': 'Toko Uji', 'product_count': noProducts ? 0 : 2, 'product_limit': 5, 'plan': 'pro'}]});
    }
    if (p == '/businesses/b1') return _json({'business_id': 'b1', 'name': 'Toko Uji', 'product_count': noProducts ? 0 : 2, 'product_limit': 5, 'plan': 'pro'});
    if (p == '/businesses/b1/products') {
      return _json({'products': noProducts ? [] : [
        {'product_id': 'p1', 'version_count': 1, 'latest_version': _pv('p1', 'Sup labu')},
        {'product_id': 'p2', 'version_count': 1, 'latest_version': _pv('p2', 'Sup jagung')},
      ]});
    }
    if (p == '/businesses/b1/daily-summary') {
      return _json({'date': '2026-12-03', 'timezone': 'Asia/Jakarta', 'count': actions.length, 'empty': actions.isEmpty, 'next': next, 'actions': actions});
    }
    if (p.contains('/refs/ulasan/')) {
      final pid = p.split('/').last.substring(2);
      return _json({'type': 'ulasan', 'id': p.split('/').last, 'label': 'Ulasan (pelanggan, formulir)', 'origin': 'Data Aktual', 'product_id': pid,
          'version_id': 'v-$pid', 'date': '2026-12-01', 'current': true, 'text': 'Segel bocor di produk $pid'});
    }
    if (p.endsWith('/versions')) return _json({'versions': []});
    if (p.endsWith('/themes')) {
      return _json({'period': null, 'unique_total': 0, 'unanalysed_in_period': 0, 'priorities': [], 'hypotheses': [], 'origins': [], 'analysis': null, 'provider': {'available': false}});
    }
    if (p.endsWith('/sources')) {
      return _json({'product_id': 'p', 'data_revision': 1, 'sources': {'ulasan': {'count': 0}, 'transaksi': {'count': 0}, 'stok': {'count': 0}, 'pasokan': {'count': 0}, 'pemakaian': {'count': 0}}, 'release': null});
    }
    if (p.endsWith('/release')) return _json({'product_id': 'p', 'released': true, 'release': null});
    if (p.endsWith('/review-links')) return _json({'links': []});
    if (p.endsWith('/reviews')) return _json({'total': 0, 'reviews': []});
    return _json({'message': 'x'}, 404);
  });
  Iterable<http.Request> get(String suffix) => reqs.where((r) => r.method == 'GET' && r.url.path.endsWith(suffix));
}

class FakeNotifier implements Notifier {
  FakeNotifier({this.supported = true, this.permission = 'default', this.answer = 'granted'});
  @override
  bool supported;
  @override
  String permission;
  String answer;
  int asked = 0;
  final shown = <String>[];
  void Function()? tap;
  @override
  Future<String> request() async {
    asked++;
    permission = answer;
    return answer;
  }

  @override
  void show(String title, String body, void Function() onTap) {
    shown.add(body);
    tap = onTap;
  }
}

AppState _app(Fake f, {Notifier? n}) {
  final st = AppState(api: ApiClient(client: f.client, baseUrl: 'http://t'), store: MemoryStore(), notifier: n ?? FakeNotifier());
  (st.store as MemoryStore).data['intro_seen'] = '1';
  (st.store as MemoryStore).data['token'] = 'tok';
  return st;
}

Future<void> _boot(WidgetTester t, AppState s, {double w = 390}) async {
  t.view.physicalSize = Size(w, 2400);
  t.view.devicePixelRatio = 1;
  addTearDown(t.view.reset);
  await s.bootstrap();
  await t.pumpWidget(SidekickApp(state: s));
  for (var i = 0; i < 8; i++) {
    await t.pump(const Duration(milliseconds: 80));
  }
}

void main() {
  testWidgets('kartu Ringkasan Harian: judul, tindakan bernomor, alasan, label asal, Produk Saya dengan chip status', (t) async {
    final f = Fake();
    await _boot(t, _app(f));
    expect(find.text('Toko Uji'), findsWidgets);
    expect(find.text('Ringkasan Harian: 2 tindakan utama'), findsOneWidget);
    expect(find.text('1'), findsWidgets);
    expect(find.text('Perbaiki keluhan "segel"'), findsOneWidget);
    expect(find.text('Alasan untuk Perbaiki keluhan "harga".'), findsOneWidget);
    expect(find.text('Asumsi pemilik'), findsOneWidget);
    expect(find.text('Data Aktual'), findsWidgets);
    expect(find.text('Produk Saya'), findsOneWidget);
    expect(find.text('Sudah dijual'), findsWidgets); // chip status of each product
  });

  testWidgets('satu tindakan -> "1 tindakan utama"; tidak ada tindakan -> kosong jujur dengan langkah berikutnya', (t) async {
    await _boot(t, _app(Fake(actions: [_act('ulasan:a', 'p1', 'Sup labu', 'Perbaiki keluhan "segel"')])));
    expect(find.text('Ringkasan Harian: 1 tindakan utama'), findsOneWidget);
    await _boot(t, _app(Fake(actions: [], next: {'target': 'ulasan', 'text': 'Belum ada hasil tersimpan. Impor ulasan atau data penjualan.'})));
    expect(find.text('Belum ada tindakan utama hari ini'), findsOneWidget);
    expect(find.text('Belum ada hasil tersimpan. Impor ulasan atau data penjualan.'), findsOneWidget);
    expect(find.textContaining('tindakan utama'), findsOneWidget);
  });

  testWidgets('akun kosong: Tambah produk (01.6), tanpa kartu ringkasan', (t) async {
    await _boot(t, _app(Fake(actions: [], noProducts: true, next: {'target': 'produk', 'text': 'Tambahkan produk pertama.'})));
    expect(find.text('Tambah produk'), findsOneWidget);
    expect(find.textContaining('Ringkasan Harian'), findsNothing);
  });

  testWidgets('login ulang: tindakan produk kedua membuka produk dan tab yang benar', (t) async {
    final f = Fake();
    final s = _app(f);
    await _boot(t, s);
    await t.tap(find.widgetWithText(OutlinedButton, 'Buka Ulasan').last);
    for (var i = 0; i < 8; i++) {
      await t.pump(const Duration(milliseconds: 80));
    }
    expect(find.byType(PostReleaseScreen), findsOneWidget);
    expect(t.widget<PostReleaseScreen>(find.byType(PostReleaseScreen)).productId, 'p2');
    expect(s.activeProductId, 'p2');
    expect(f.get('/businesses/b1/products/p2/themes'), isNotEmpty);
    expect(f.get('/businesses/b1/products/p1/themes'), isEmpty);
  });

  testWidgets('tindakan penjualan membuka tab Penjualan, rekomendasi membuka 02.5 produk itu', (t) async {
    final f = Fake(actions: [
      _act('rencana:x', 'p1', 'Sup labu', 'Siapkan 25 kemasan untuk 2026-12-01', target: 'penjualan', kind: 'rencana'),
      _act('rekomendasi:y', 'p2', 'Sup jagung', 'Tinjau rekomendasi', target: 'rekomendasi', kind: 'rekomendasi'),
    ]);
    await _boot(t, _app(f));
    await t.tap(find.widgetWithText(OutlinedButton, 'Buka Prediksi'));
    for (var i = 0; i < 8; i++) {
      await t.pump(const Duration(milliseconds: 80));
    }
    expect(t.widget<PostReleaseBody>(find.byType(PostReleaseBody)).initialTab, 1);
    await t.tap(find.byTooltip('Kembali'));
    await t.pumpAndSettle();
    await t.tap(find.widgetWithText(OutlinedButton, 'Buka Rekomendasi'));
    for (var i = 0; i < 8; i++) {
      await t.pump(const Duration(milliseconds: 80));
    }
    expect(t.widget<ReadinessScreen>(find.byType(ReadinessScreen)).productId, 'p2');
  });

  testWidgets('Lihat bukti membuka kutipan di produk yang benar (bottom sheet di ponsel)', (t) async {
    final f = Fake();
    await _boot(t, _app(f));
    await t.tap(find.text('Lihat bukti').last);
    for (var i = 0; i < 8; i++) {
      await t.pump(const Duration(milliseconds: 80));
    }
    expect(f.get('/businesses/b1/refs/ulasan/r-p2'), isNotEmpty);
    expect(find.text('Segel bocor di produk p2'), findsOneWidget);
  });

  testWidgets('keputusan: dialog catatan -> POST ber-Idempotency-Key ke tindakan itu, kartu menunjukkan Diterima', (t) async {
    final f = Fake();
    await _boot(t, _app(f));
    await t.tap(find.widgetWithText(OutlinedButton, 'Terima').first);
    await t.pumpAndSettle();
    await t.enterText(find.byKey(const Key('decision-note')), 'Ganti segel minggu ini');
    await t.tap(find.text('Simpan keputusan'));
    for (var i = 0; i < 8; i++) {
      await t.pump(const Duration(milliseconds: 80));
    }
    final post = f.reqs.singleWhere((r) => r.method == 'POST' && r.url.path.endsWith('/decision'));
    expect(post.url.path, '/businesses/b1/daily-actions/ulasan:a/decision');
    expect(jsonDecode(post.body), {'decision': 'diterima', 'note': 'Ganti segel minggu ini'});
    expect(post.headers['Idempotency-Key'], isNotEmpty);
    expect(find.text('Diterima'), findsOneWidget);
    expect(find.text('Ganti segel minggu ini'), findsOneWidget);
  });

  testWidgets('sapaan maskot sekali per sesi: membangun ulang dan kembali ke Beranda tidak mengulang', (t) async {
    final s = _app(Fake());
    await _boot(t, s);
    expect(s.greetCount, 1);
    await t.tap(find.widgetWithText(OutlinedButton, 'Buka Ulasan').first);
    for (var i = 0; i < 8; i++) {
      await t.pump(const Duration(milliseconds: 80));
    }
    await t.tap(find.byTooltip('Kembali'));
    await t.pumpAndSettle();
    expect(s.greetCount, 1);
  });

  testWidgets('notifikasi: mati bawaan; izin ditolak tetap mati tanpa menyimpan; diberi izin -> disimpan; platform tanpa dukungan jujur', (t) async {
    final f = Fake();
    final n = FakeNotifier(answer: 'denied');
    final s = _app(f, n: n);
    await _boot(t, s);
    expect(s.notificationsEnabled, false);
    expect(n.asked, 0); // the browser is never asked before the owner taps
    await t.tap(find.byTooltip('Nyalakan pengingat Ringkasan Harian'));
    await t.pumpAndSettle();
    expect(n.asked, 1);
    expect(find.textContaining('Izin notifikasi tidak diberikan'), findsOneWidget);
    expect(s.notificationsEnabled, false);
    expect(f.reqs.where((r) => r.url.path == '/me/preferences'), isEmpty);
    n.answer = 'granted';
    await t.tap(find.byTooltip('Nyalakan pengingat Ringkasan Harian'));
    await t.pumpAndSettle();
    expect(s.notificationsEnabled, true);
    expect(jsonDecode(f.reqs.singleWhere((r) => r.url.path == '/me/preferences').body), {'notifications_enabled': true});

    await t.pumpWidget(const SizedBox());
    final s2 = _app(Fake(), n: FakeNotifier(supported: false, permission: 'unsupported'));
    await _boot(t, s2);
    await t.tap(find.byTooltip('Nyalakan pengingat Ringkasan Harian'));
    await t.pumpAndSettle();
    expect(find.textContaining('belum tersedia di perangkat ini'), findsOneWidget);
    expect(s2.notificationsEnabled, false);
  });

  testWidgets('notifikasi menyala + izin diberikan: sekali per hari, mengetuknya membuka produk tindakan pertama', (t) async {
    final f = Fake(notifications: true);
    final n = FakeNotifier(permission: 'granted');
    final s = _app(f, n: n);
    await _boot(t, s);
    expect(n.shown, ['Ringkasan Harian: 2 tindakan utama']);
    await t.pumpWidget(const SizedBox());
    await _boot(t, s); // same day again: not repeated
    expect(n.shown.length, 1);
    n.tap!();
    for (var i = 0; i < 8; i++) {
      await t.pump(const Duration(milliseconds: 80));
    }
    expect(t.widget<PostReleaseScreen>(find.byType(PostReleaseScreen)).productId, 'p1');
  });

  testWidgets('desktop 1440: bukti terbuka di samping ringkasan', (t) async {
    final f = Fake();
    await _boot(t, _app(f), w: 1440);
    await t.tap(find.text('Lihat bukti').first);
    for (var i = 0; i < 8; i++) {
      await t.pump(const Duration(milliseconds: 80));
    }
    expect(find.text('Bukti: Ulasan (pelanggan, formulir)'), findsOneWidget);
    expect(find.text('Ringkasan Harian: 2 tindakan utama'), findsOneWidget);
  });
}
