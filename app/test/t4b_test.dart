// ignore_for_file: curly_braces_in_flow_control_structures
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';
import 'package:sidekick_app/core/api.dart';
import 'package:sidekick_app/core/app_state.dart';
import 'package:sidekick_app/core/models.dart';
import 'package:sidekick_app/core/review.dart';
import 'package:sidekick_app/core/nav.dart';
import 'package:sidekick_app/core/storage.dart';
import 'package:sidekick_app/core/theme.dart';
import 'package:sidekick_app/screens/chat.dart';
import 'package:sidekick_app/screens/compare.dart';
import 'package:sidekick_app/screens/home.dart' show ContextPanel;
import 'package:sidekick_app/screens/readiness.dart';
import 'dart:async';
import 'package:sidekick_app/core/analysis.dart';
import 'package:flutter/services.dart';
import 'package:sidekick_app/ui/mascot.dart';
import 'package:sidekick_app/ui/widgets.dart' show PrimaryButton;

http.Response _json(Object o, [int s = 200]) =>
    http.Response(jsonEncode(o), s, headers: {'content-type': 'application/json; charset=utf-8'});

Map<String, dynamic> _ver(int n, {String price = '45000.00'}) => {
      'version_id': 'v$n', 'version_no': n, 'product_id': 'p1', 'stage': 'Prarilis', 'name': 'Pouch kabel lipat',
      'description': 'd', 'industry': 'Ritel/D2C', 'price': price, 'currency': 'IDR', 'unit': 'per buah', 'target': 't', 'variants': []
    };

Map<String, dynamic> _prod(int versions) => {
      'product_id': 'p1', 'business_id': 'b1', 'version_count': versions, 'latest_version': _ver(versions)
    };

const _base = '/businesses/b1/products/p1/versions/1';

Map<String, dynamic> _readiness({String status = 'Revisi Dulu', List<String> missing = const [], List<String> reasons = const [], String? down}) => {
      'status': status, 'computed_status': status, 'model_opinion': null, 'reasons': reasons, 'missing': missing,
      'downgrade_reason': down, 'cap_note': 'Dukungan simulasi saja membatasi status pada Siap Uji Pasar Terbatas.', 'previous_status': null
    };

Map<String, dynamic> _claim({String id = 'k1', String text = '1 dari 3 persona menolak.', String? orig, String? corr, String? reason, bool lowered = false}) => {
      'claim_id': id, 'text': text, 'kind': 'umum', 'supported': true,
      'original_text': ?orig,
      'correction': ?corr,
      'reason': ?reason,
      'lowered': lowered,
      'refs': [
        {'type': 'reaksi', 'id': 'rx1', 'quote': null}
      ],
    };

Map<String, dynamic> _recRun(String status, {String id = 'rr1', List<Map<String, dynamic>> claims = const [], List<Map<String, dynamic>> reviews = const [],
    String? hold, String? question, String? provider = 'fixture', Map<String, dynamic>? latest, List<String> stagesOnly = const []}) {
  final recs = [
    if (status != 'berjalan' || stagesOnly.contains('draf')) {'recommendation_id': 'r1', 'seq': 1, 'stage': 'draf', 'summary': 's', 'claims': claims, 'model_status': 'Revisi Dulu', 'actions': [], 'assumptions': []},
    if (status == 'diterbitkan')
      {'recommendation_id': 'r2', 'seq': 2, 'stage': 'diterbitkan', 'summary': 'Ringkasan terbit.', 'claims': claims, 'model_status': 'Siap Uji Pasar Terbatas',
       'actions': ['Uji dengan 20 calon pembeli'], 'assumptions': ['Harga tetap']},
  ];
  return {
    'rec_run_id': id, 'status': status, 'mode': 'fixture', 'provider': provider, 'hold_reason': hold, 'data_question': question,
    'published': status == 'diterbitkan', 'recommendations': recs, 'reviews': reviews, 'finished_at': '2026-12-03T10:00:00+07:00',
    'latest_published': latest,
  };
}

Map<String, dynamic> _review({String verdict = 'Turunkan keyakinan', String model = 'Terkonfirmasi', int attempt = 1}) => {
      'review_id': 'rv$attempt', 'attempt': attempt, 'status': 'selesai', 'verdict': verdict, 'model_verdict': model,
      'reasons': ['Angka tidak cocok dengan sumber'], 'findings': [], 'objections': [
        {'text': 'Belum ada uji pembeli nyata', 'important': true, 'ref': null}
      ],
      'deterministic': [
        {'check': 'persona', 'claim_id': 'k1', 'ok': false, 'detail': 'Hitungan persona tidak cocok: 1 dari 3'}
      ],
      'corrected_claims': [], 'data_question': null, 'failure_reason': null,
    };

class M {
  final gets = <String, Object?>{};
  final posts = <http.Request>[];
  final Map<String, http.Response Function(http.Request)> onPost = {};
  int readinessGets = 0;
  late final client = MockClient((req) async {
    final path = req.url.path;
    if (req.method == 'GET') {
      if (path.endsWith('/readiness')) readinessGets++;
      if (path.startsWith('/businesses/b1/refs/')) {
        return _json({'type': 'reaksi', 'id': 'rx1', 'label': 'Tanggapan persona', 'origin': 'Data Demo', 'product_id': 'p1', 'version_id': 'v1',
          'date': '2026-11-20T09:00:00+07:00', 'text': 'Teks asli tanggapan persona', 'current': false, 'superseded': true, 'note': 'Sudah digantikan oleh run yang lebih baru.'});
      }
      if (path == '/businesses/b1/chat-quota') return _json(gets[path] ?? {'limit': 10, 'used': 0, 'remaining': 10, 'reset_at': '2026-12-04T00:00:00+07:00', 'timezone': 'Asia/Jakarta'});
      final v = gets[path];
      if (v == null) return _json({'message': 'Belum ada', 'code': 'no_run'}, 404);
      if (v is http.Response Function(http.Request)) return v(req);
      return _json(v);
    }
    posts.add(req);
    final h = onPost[path];
    return h == null ? _json({'message': 'x'}, 404) : h(req);
  });

  void defaults({int versions = 1, Map<String, dynamic>? rec, Map<String, dynamic>? readiness, Map<String, dynamic>? analysis}) {
    gets['/businesses/b1/products/p1/versions'] = {'versions': [for (var i = 1; i <= versions; i++) _ver(i)]};
    gets['$_base/analysis-run'] = analysis ?? {'run_id': 'a1', 'status': 'selesai', 'mode': 'fixture'};
    if (rec != null) gets['$_base/recommendation-run'] = rec;
    gets['$_base/readiness'] = readiness ?? _readiness(missing: ['Kriteria pemilik untuk versi ini, tercatat sebelum penilaian']);
    gets['$_base/readiness/history'] = {'assessments': []};
    gets['$_base/criteria'] = {'criteria': []};
    gets['$_base/real-tests'] = {'tests': []};
    gets['$_base/decisions'] = {'decisions': []};
    gets['$_base/hypotheses'] = {'hypotheses': []};
    gets['$_base/consultation'] = {'messages': []};
  }
}

AppState _app(M m, {int versions = 1, bool demo = true}) {
  final a = AppState(api: ApiClient(client: m.client, baseUrl: 'http://t'), store: MemoryStore())..api.token = 't';
  a.business = Business('b1', 'Usaha Demo', 1, 1, isDemo: demo);
  a.businesses = [a.business!];
  a.products = [Product.fromJson(_prod(versions))];
  return a;
}

void _size(WidgetTester t, double w, double h) {
  t.view.physicalSize = Size(w, h);
  t.view.devicePixelRatio = 1;
  addTearDown(t.view.reset);
}

Widget _host(AppState s, Widget home, {bool reduced = false}) => AppScope(
    state: s,
    child: MaterialApp(
        navigatorKey: rootNavigatorKey,
        theme: buildTheme(),
        builder: (c, w) => MediaQuery(data: MediaQuery.of(c).copyWith(disableAnimations: reduced), child: w!),
        home: home));

Future<void> _settle(WidgetTester t) async {
  await t.pump();
  await t.pump(const Duration(milliseconds: 50));
  await t.pump(const Duration(milliseconds: 50));
  await t.pump(const Duration(milliseconds: 50));
}

void main() {
  priceTests();
  testWidgets('U5 consult chat: opening a history does not animate Kiki; a NEW reply plays one gesture', (t) async {
    _size(t, 390, 2400);
    final m = M()..defaults();
    m.gets['$_base/analysis-run'] = {'run_id': 'a1', 'status': 'selesai', 'mode': 'fixture', 'steps': []};
    m.gets['$_base/competitors'] = {'offers': [], 'product': {}, 'research_failed': false};
    m.gets['$_base/reactions'] = {'personas': [], 'origins': [], 'counts': {'Tertarik': 0, 'Ragu': 0, 'Menolak': 0, 'gagal': 0, 'menunggu': 0, 'total_persona': 0}};
    m.gets['$_base/consultation'] = {'messages': [
      {'message_id': 'q1', 'seq': 1, 'role': 'owner', 'content': 'Mengapa Revisi Dulu?', 'refs': [], 'origin': null},
      {'message_id': 'a1', 'seq': 2, 'role': 'konsultan', 'content': 'Karena bukti belum cukup.', 'refs': [], 'origin': 'Data Demo'},
    ]};
    m.onPost['$_base/consultation/messages'] = (_) => _json({'user_message': {'message_id': 'q2', 'seq': 3}, 'reply': {'message_id': 'a2', 'seq': 4, 'role': 'konsultan', 'content': 'Jawaban baru.', 'refs': [], 'origin': 'Data Demo'}});
    final app = _app(m);
    await t.pumpWidget(_host(app, const ChatScreen(consult: true)));
    await _settle(t);
    await t.pump(const Duration(milliseconds: 400));
    expect(app.consultFor(app.products.first, 1).messages.length, 2);
    expect(t.binding.transientCallbackCount, 0, reason: 'history opened: no animation per old message');
    await t.enterText(find.byKey(const Key('consult-input')), 'Apa lagi?');
    await t.pump();
    await t.tap(find.byKey(const Key('consult-send')));
    await _settle(t);
    expect(app.consultFor(app.products.first, 1).messages.length, 4);
    expect(t.binding.transientCallbackCount, greaterThan(0), reason: 'new reply: one short gesture');
    await t.pump(const Duration(milliseconds: 700));
    expect(t.binding.transientCallbackCount, 0);
  });

  testWidgets('U5 02.5 failed load hides the hypotheses section (no misleading "(0)")', (t) async {
    _size(t, 390, 2600);
    final m = M()..defaults(rec: _recRun('diterbitkan'));
    m.gets['$_base/readiness'] = (http.Request _) => _json({'message': 'Gagal memuat'}, 500);
    m.gets['$_base/recommendation-run'] = (http.Request _) => _json({'message': 'Gagal memuat'}, 500);
    await t.pumpWidget(_host(_app(m), const ReadinessScreen()));
    await _settle(t);
    expect(find.text('Rekomendasi belum dapat dimuat'), findsOneWidget);
    expect(find.textContaining('Hipotesis untuk diuji'), findsNothing);
  });
  testWidgets('02.5 analysis required: honest state, no start button', (t) async {
    _size(t, 390, 2600);
    final m = M()..defaults(analysis: {'run_id': 'a1', 'status': 'gagal', 'mode': 'fixture'});
    await t.pumpWidget(_host(_app(m), const ReadinessScreen()));
    await _settle(t);
    expect(find.textContaining('Analisis diperlukan'), findsOneWidget);
    expect(find.text('Susun Rekomendasi'), findsNothing);
    expect(find.text('Status saat ini'), findsOneWidget);
  });

  testWidgets('02.5 personal mode is explained; nothing is started from the app', (t) async {
    _size(t, 390, 2600);
    final m = M()..defaults(analysis: {'run_id': 'a1', 'status': 'selesai', 'mode': 'personal'});
    await t.pumpWidget(_host(_app(m), const ReadinessScreen()));
    await _settle(t);
    expect(find.textContaining('mode pribadi'), findsOneWidget);
    expect(find.text('Susun Rekomendasi'), findsNothing);
  });

  testWidgets('02.5 not configured: honest message; retry sends a NEW idempotency key', (t) async {
    _size(t, 390, 2600);
    final m = M()
      ..defaults(rec: _recRun('gagal', provider: null, hold: 'Layanan AI belum dikonfigurasi di server.'));
    m.onPost['$_base/recommendations'] = (_) => _json(_recRun('gagal', provider: null, hold: 'Layanan AI belum dikonfigurasi di server.'), 202);
    await t.pumpWidget(_host(_app(m), const ReadinessScreen()));
    await _settle(t);
    expect(find.textContaining('belum dikonfigurasi'), findsWidgets);
    await t.tap(find.text('Coba lagi'));
    await _settle(t);
    await t.tap(find.text('Coba lagi'));
    await _settle(t);
    final keys = [for (final r in m.posts) r.headers['Idempotency-Key']];
    expect(keys.length, 2);
    expect(keys[0], isNot(keys[1]));
  });

  testWidgets('02.5 running shows only real stages; held, needs-data (one question) and failed are distinct', (t) async {
    _size(t, 390, 3000);
    var m = M()..defaults(rec: _recRun('berjalan', stagesOnly: ['draf']));
    await t.pumpWidget(_host(_app(m), const ReadinessScreen()));
    await _settle(t);
    expect(find.text('Draf Reporting Agent selesai'), findsOneWidget);
    expect(find.textContaining('Pemeriksaan Critic ke-1'), findsNothing);
    expect(find.textContaining('%'), findsNothing);
    await t.pumpWidget(const SizedBox());

    m = M()..defaults(rec: _recRun('ditahan', hold: 'Pemeriksaan Critic gagal, rekomendasi ditahan'));
    await t.pumpWidget(_host(_app(m), const ReadinessScreen()));
    await _settle(t);
    expect(find.textContaining('Percobaan terbaru gagal'), findsOneWidget);
    await t.pumpWidget(const SizedBox());

    m = M()..defaults(rec: _recRun('perlu_data', question: 'Berapa calon pembeli yang bersedia membeli di Rp45.000?'));
    await t.pumpWidget(_host(_app(m), const ReadinessScreen()));
    await _settle(t);
    expect(find.textContaining('Berapa calon pembeli yang bersedia membeli'), findsOneWidget);
    await t.pumpWidget(const SizedBox());

    m = M()..defaults(rec: _recRun('gagal', hold: 'Layanan AI gagal: timeout'));
    await t.pumpWidget(_host(_app(m), const ReadinessScreen()));
    await _settle(t);
    // U2: the technical reason stays in the server log; the owner reads one plain sentence and can retry
    expect(find.textContaining('Percobaan terbaru gagal: gangguan teknis'), findsOneWidget);
    expect(find.textContaining('timeout'), findsNothing);
    expect(find.text('Coba lagi (permintaan baru)'), findsOneWidget);
  });

  testWidgets('02.5 published: correction beside latest text, reason visible, lowered marked, Critic tightening shown; older published stays when a newer attempt failed', (t) async {
    _size(t, 390, 4000);
    final claims = [
      _claim(text: '1 dari 5 persona menolak harga; harga tema minor.', orig: 'Harga adalah keluhan utama.', corr: 'Harga hanya 1 dari 9 ulasan 2026-11-01 sampai 2026-11-30 (tema minor).',
          reason: 'Harga bukan tema tertinggi', lowered: true),
    ];
    final pub = _recRun('diterbitkan', claims: claims, reviews: [_review()]);
    final m = M()
      ..defaults(
          rec: _recRun('gagal', id: 'rr2', hold: 'Layanan AI gagal', latest: pub),
          readiness: _readiness(status: 'Siap Uji Pasar Terbatas', missing: ['Uji nyata (Data Aktual)'], reasons: ['Dukungan simulasi hanya membuka uji pasar terbatas.']));
    await t.pumpWidget(_host(_app(m), const ReadinessScreen()));
    await _settle(t);
    expect(find.textContaining('Percobaan terbaru gagal'), findsOneWidget); // newer attempt failed...
    expect(find.text('Rekomendasi terakhir berhasil'), findsOneWidget); // ...but the last valid one stays, labelled
    expect(find.text('1 dari 5 persona menolak harga; harga tema minor.'), findsOneWidget);
    expect(find.textContaining('Teks awal (sebelum revisi): Harga adalah keluhan utama.'), findsOneWidget);
    expect(find.textContaining('Koreksi Critic: Harga hanya 1 dari 9'), findsOneWidget);
    expect(find.textContaining('Alasan: Harga bukan tema tertinggi'), findsOneWidget);
    expect(find.text('Keyakinan diturunkan'), findsOneWidget);
    expect(find.textContaining('Pemeriksaan Python memperketatnya menjadi Turunkan keyakinan'), findsOneWidget);
    expect(find.textContaining('Hitungan persona tidak cocok'), findsOneWidget);
    expect(find.text('Uji dengan 20 calon pembeli'), findsOneWidget);
    expect(find.text('Harga tetap'), findsOneWidget);
    // three-level scale, current one named in text
    expect(find.text('Status saat ini'), findsOneWidget);
    expect(find.text('Siap Diluncurkan'), findsWidgets);
  });

  testWidgets('02.5 mascot: success once when observed finishing; needsEvidence stays when status cannot rise', (t) async {
    _size(t, 390, 3000);
    final claims = [_claim()];
    final m = M()
      ..defaults(rec: _recRun('berjalan', stagesOnly: ['draf']), readiness: _readiness(status: 'Siap Uji Pasar Terbatas', missing: ['Uji nyata']));
    final app = _app(m);
    await t.pumpWidget(_host(app, const ReadinessScreen()));
    await _settle(t);
    var mascot = t.widget<Mascot>(find.byType(Mascot));
    expect(mascot.state, MascotState.thinking);
    m.gets['$_base/recommendation-run'] = _recRun('diterbitkan', claims: claims);
    await t.pump(const Duration(seconds: 2));
    await _settle(t);
    mascot = t.widget<Mascot>(find.byType(Mascot));
    expect(mascot.state, MascotState.success); // acknowledged once
    await t.pump(const Duration(milliseconds: 3500));
    await t.pump();
    mascot = t.widget<Mascot>(find.byType(Mascot));
    expect(mascot.state, MascotState.needsEvidence); // run completed, but more evidence is needed
    // second visit: no replay of success
    await t.pumpWidget(const SizedBox());
    await t.pumpWidget(_host(app, const ReadinessScreen()));
    await _settle(t);
    expect(t.widget<Mascot>(find.byType(Mascot)).state, MascotState.needsEvidence);
  });

  testWidgets('refs open the evidence sheet with origin, version, date, original text, superseded mark; focus returns', (t) async {
    _size(t, 390, 4000);
    final m = M()..defaults(rec: _recRun('diterbitkan', claims: [_claim()], reviews: [_review(verdict: 'Terkonfirmasi', model: 'Terkonfirmasi')]));
    await t.pumpWidget(_host(_app(m), const ReadinessScreen()));
    await _settle(t);
    await t.tap(find.text('Tanggapan persona'));
    await _settle(t);
    expect(find.text('Teks asli tanggapan persona'), findsOneWidget);
    expect(find.text('Digantikan'), findsOneWidget);
    expect(find.text('Versi 1'), findsWidgets);
    expect(find.text('Data Demo'), findsWidgets);
    await t.tap(find.byTooltip('Tutup bukti'));
    await _settle(t);
    await t.pump(const Duration(milliseconds: 400));
    expect(FocusManager.instance.primaryFocus?.debugLabel, 'evidence-origin');
  });

  testWidgets('real test panel: per-field errors, owner must confirm, demo test explained as not counting', (t) async {
    _size(t, 390, 3000);
    final m = M()..defaults(rec: _recRun('diterbitkan', claims: [_claim()]));
    var tests = <Map<String, dynamic>>[];
    m.onPost['$_base/real-tests'] = (r) {
      final b = jsonDecode(r.body) as Map;
      if ((b['interested'] as int) > (b['participants'] as int)) {
        return _json({'errors': [{'field': 'interested', 'message': 'Peserta yang tertarik tidak boleh melebihi jumlah peserta'}]}, 422);
      }
      tests = [{'test_id': 't1', 'origin': 'Data Demo', 'observed_on': '2026-12-03', 'participants': b['participants'], 'interested': b['interested'], 'notes': null}];
      m.gets['$_base/real-tests'] = {'tests': tests};
      return _json({'test_id': 't1'}, 201);
    };
    await t.pumpWidget(_host(_app(m), const ReadinessScreen()));
    await _settle(t);
    await t.tap(find.text('Catat Uji Nyata'));
    await _settle(t);
    expect(find.text('Kriteria dan uji nyata · versi 1'), findsOneWidget);
    expect(find.textContaining('Usaha demo: uji selalu dicatat sebagai Data Demo'), findsOneWidget);
    // missing fields + no confirmation: errors beside fields, nothing posted
    await t.ensureVisible(find.text('Catat uji'));
    await t.tap(find.text('Catat uji'));
    await _settle(t);
    expect(find.text('Isi jumlah peserta, minimal 1'), findsOneWidget);
    expect(find.text('Konfirmasi dulu bahwa uji ini benar-benar terjadi.'), findsOneWidget);
    expect(m.posts, isEmpty);
    // more interested than participants
    await t.enterText(find.byKey(const Key('test-participants')), '5');
    await t.enterText(find.byKey(const Key('test-interested')), '9');
    await t.tap(find.byKey(const Key('test-confirm')));
    await t.tap(find.text('Catat uji'));
    await _settle(t);
    expect(find.text('Yang tertarik tidak boleh melebihi jumlah peserta'), findsOneWidget);
    expect(m.posts, isEmpty);
    await t.enterText(find.byKey(const Key('test-interested')), '3');
    await t.tap(find.text('Catat uji'));
    await _settle(t);
    expect(m.posts.length, 1);
    final body = jsonDecode(m.posts.single.body) as Map;
    expect(body['origin'], 'Data Demo');
    expect(find.textContaining('Tidak dihitung: berasal dari Data Demo'), findsOneWidget);
  });

  testWidgets('decision is recorded separately: status and readiness are not refetched or changed; launch while lower states the missing evidence', (t) async {
    _size(t, 390, 4000);
    final m = M()
      ..defaults(rec: _recRun('diterbitkan', claims: [_claim()]), readiness: _readiness(missing: ['Uji nyata (Data Aktual) yang memenuhi kriteria']));
    m.onPost['$_base/decisions'] = (r) {
      m.gets['$_base/decisions'] = {'decisions': [{'decision_id': 'd1', 'action': (jsonDecode(r.body) as Map)['action'], 'note': null, 'created_at': '2026-12-03T10:00:00+07:00'}]};
      return _json({'decision_id': 'd1'}, 201);
    };
    await t.pumpWidget(_host(_app(m), const ReadinessScreen()));
    await _settle(t);
    final before = m.readinessGets;
    await t.ensureVisible(find.byKey(const Key('decision-luncurkan')));
    await t.tap(find.byKey(const Key('decision-luncurkan')));
    await _settle(t);
    await t.tap(find.text('Tetap pilih Luncurkan'));
    await _settle(t);
    await t.tap(find.text('Catat keputusan'));
    await _settle(t);
    expect(find.textContaining('Status kesiapan tidak berubah'), findsWidgets);
    expect(m.readinessGets, before); // recording a decision never re-reads or changes the status
    expect(find.text('Status saat ini'), findsOneWidget);
    final r = jsonDecode(m.posts.single.body) as Map;
    expect(r['action'], 'Luncurkan');
    // owner's own words
    await t.tap(find.byKey(const Key('decision-sendiri')));
    await _settle(t);
    await t.enterText(find.byKey(const Key('decision-own')), 'Tunggu uji minggu depan');
    await t.tap(find.text('Catat keputusan'));
    await _settle(t);
    expect((jsonDecode(m.posts.last.body) as Map)['action'], 'Tunggu uji minggu depan');
  });

  testWidgets('U3 a structured Reporting action shows its "what" (never a raw map)', (t) async {
    _size(t, 390, 4000);
    final rec = _recRun('diterbitkan', claims: [_claim()]);
    ((rec['recommendations'] as List).last as Map)['actions'] = [
      {'what': 'Tawarkan cup lebih kecil ke 15 mahasiswa', 'why': 'w', 'measure': 'm', 'refs': []}
    ];
    final m = M()..defaults(rec: rec);
    await t.pumpWidget(_host(_app(m), const ReadinessScreen()));
    await _settle(t);
    expect(find.textContaining('Tawarkan cup lebih kecil ke 15 mahasiswa'), findsWidgets);
    expect(find.textContaining('{what'), findsNothing);
  });

  group('U3: dialog saat memilih keputusan yang bertentangan', () {
    M conflict({String status = 'Siap Uji Pasar Terbatas'}) {
      final m = M()
        ..defaults(rec: _recRun('diterbitkan', claims: [_claim()]), readiness: _readiness(status: status, missing: ['Uji nyata (Data Aktual) yang memenuhi kriteria']));
      m.onPost['$_base/decisions'] = (r) {
        m.gets['$_base/decisions'] = {'decisions': [{'decision_id': 'd1', 'action': 'Luncurkan', 'note': 'catatanku', 'created_at': '2026-12-03T10:00:00+07:00'}]};
        return _json({'decision_id': 'd1'}, 201);
      };
      return m;
    }

    Future<void> closed(WidgetTester t) async {
      await t.pump(const Duration(milliseconds: 400));
      await t.pump(const Duration(milliseconds: 400));
    }

    Future<void> chip(WidgetTester t, String k) async {
      await t.ensureVisible(find.byKey(Key('decision-$k')));
      await t.tap(find.byKey(Key('decision-$k')));
      await _settle(t);
    }

    bool selected(WidgetTester t, String k) => t.widget<ChoiceChip>(find.byKey(Key('decision-$k'))).selected;

    Future<void> save(WidgetTester t) async {
      await t.ensureVisible(find.text('Catat keputusan'));
      await t.tap(find.text('Catat keputusan'));
      await _settle(t);
    }

    for (final st in ['Siap Uji Pasar Terbatas', 'Revisi Dulu']) {
      testWidgets('status "$st": pressing Luncurkan opens the dialog at once, before it counts as chosen; no POST', (t) async {
        _size(t, 390, 4000);
        final m = conflict(status: st);
        await t.pumpWidget(_host(_app(m), const ReadinessScreen()));
        await _settle(t);
        await chip(t, 'luncurkan');
        final d = find.byType(AlertDialog);
        expect(d, findsOneWidget);
        for (final x in ['Tetap pilih Luncurkan untuk Pouch kabel lipat V1?', st, 'Uji nyata (Data Aktual) yang memenuhi kriteria', 'Kembali meninjau']) {
          expect(find.descendant(of: d, matching: find.textContaining(x)), findsWidgets, reason: x);
        }
        expect(selected(t, 'luncurkan'), isFalse);
        expect(find.text('Catat keputusan'), findsNothing);
        expect(m.posts, isEmpty);
        // default focus: the safe action
        final f = FocusManager.instance.primaryFocus!.context!;
        expect(find.descendant(of: find.ancestor(of: find.byWidget(f.widget), matching: find.byType(TextButton)), matching: find.text('Kembali meninjau')), findsWidgets);
      });
    }

    testWidgets('U4a: "Revisi Dulu" without missing items shows the specific reasons (cleaned, max 3, short), not the generic fallback', (t) async {
      _size(t, 390, 4000);
      final m = M()
        ..defaults(rec: _recRun('diterbitkan', claims: [_claim()]), readiness: _readiness(status: 'Revisi Dulu', reasons: [
          'Konsep belum cukup jelas atau ada keberatan penting.',
          'Reaksi 0159e64f-1111-2222-3333-444455556666 {"x": 1} menolak harga.',
          'Alasan ketiga yang sangat panjang ${'sekali ' * 40}selesai.',
          'Alasan keempat tidak boleh tampil.',
        ]));
      await t.pumpWidget(_host(_app(m), const ReadinessScreen()));
      await _settle(t);
      await chip(t, 'luncurkan');
      final d = find.byType(AlertDialog);
      expect(find.descendant(of: d, matching: find.textContaining('Lihat alasan status di halaman ini')), findsNothing);
      expect(find.descendant(of: d, matching: find.textContaining('Konsep belum cukup jelas')), findsOneWidget);
      expect(find.descendant(of: d, matching: find.text('• Reaksi menolak harga.')), findsOneWidget);
      expect(find.descendant(of: d, matching: find.textContaining('Alasan keempat')), findsNothing);
      expect(find.descendant(of: d, matching: find.textContaining('selesai.')), findsNothing); // long reason shortened
      expect(find.descendant(of: d, matching: find.textContaining('…')), findsOneWidget);
    });

    testWidgets('U4a: no missing and no reasons: the model downgrade reason is shown; the fallback only when everything is empty', (t) async {
      _size(t, 390, 4000);
      final m = M()
        ..defaults(rec: _recRun('diterbitkan', claims: [_claim()]), readiness: _readiness(status: 'Revisi Dulu', down: 'Critic menurunkan status karena klaim harga tanpa bukti.'));
      await t.pumpWidget(_host(_app(m), const ReadinessScreen()));
      await _settle(t);
      await chip(t, 'luncurkan');
      expect(find.descendant(of: find.byType(AlertDialog), matching: find.textContaining('Critic menurunkan status')), findsOneWidget);
      expect(find.textContaining('Lihat alasan status di halaman ini'), findsNothing);
    });

    testWidgets('U4a: everything empty: fallback sentence', (t) async {
      _size(t, 390, 4000);
      final m = M()..defaults(rec: _recRun('diterbitkan', claims: [_claim()]), readiness: _readiness(status: 'Revisi Dulu'));
      await t.pumpWidget(_host(_app(m), const ReadinessScreen()));
      await _settle(t);
      await chip(t, 'luncurkan');
      expect(find.descendant(of: find.byType(AlertDialog), matching: find.textContaining('Lihat alasan status di halaman ini')), findsOneWidget);
    });

    testWidgets('cancel / Escape / Android back: previous choice restored, note kept, no POST', (t) async {
      _size(t, 390, 4000);
      final m = conflict();
      await t.pumpWidget(_host(_app(m), const ReadinessScreen()));
      await _settle(t);
      await chip(t, 'tahan');
      await t.enterText(find.byType(TextField), 'catatanku');
      for (final how in ['button', 'escape', 'back']) {
        await chip(t, 'luncurkan');
        expect(find.byType(AlertDialog), findsOneWidget, reason: how);
        if (how == 'button') await t.tap(find.text('Kembali meninjau'));
        if (how == 'escape') await t.sendKeyEvent(LogicalKeyboardKey.escape);
        if (how == 'back') await t.binding.handlePopRoute(); // Android back
        await closed(t);
        expect(find.byType(AlertDialog), findsNothing, reason: how);
        expect(selected(t, 'tahan'), isTrue, reason: how);
        expect(selected(t, 'luncurkan'), isFalse, reason: how);
        expect(find.text('catatanku'), findsOneWidget, reason: how);
      }
      expect(m.posts, isEmpty);
    });

    testWidgets('confirm marks it chosen; "Catat keputusan" saves once with an Idempotency-Key and shows no second dialog', (t) async {
      _size(t, 390, 4000);
      final m = conflict();
      await t.pumpWidget(_host(_app(m), const ReadinessScreen()));
      await _settle(t);
      await chip(t, 'luncurkan');
      await t.tap(find.text('Tetap pilih Luncurkan'));
      await closed(t);
      expect(selected(t, 'luncurkan'), isTrue);
      expect(find.textContaining('kamu akan diminta mengonfirmasi', findRichText: true), findsNothing);
      await save(t);
      expect(find.byType(AlertDialog), findsNothing);
      expect(m.posts.length, 1);
      expect(m.posts.single.headers['Idempotency-Key'], isNotEmpty);
      expect((jsonDecode(m.posts.single.body) as Map)['action'], 'Luncurkan');
    });

    testWidgets('double tap on the chip and on save: one dialog, exactly one POST', (t) async {
      _size(t, 390, 4000);
      final m = conflict();
      final gate = Completer<void>();
      final inner = m.onPost['$_base/decisions']!;
      final slow = MockClient((req) async {
        if (req.method == 'POST' && req.url.path.endsWith('/decisions')) {
          m.posts.add(req);
          await gate.future;
          return inner(req);
        }
        return m.client.send(http.Request(req.method, req.url)..headers.addAll(req.headers)..body = req.body).then(http.Response.fromStream);
      });
      final a = AppState(api: ApiClient(client: slow, baseUrl: 'http://t'), store: MemoryStore())..api.token = 't';
      a.business = Business('b1', 'Usaha Demo', 1, 1, isDemo: true);
      a.businesses = [a.business!];
      a.products = [Product.fromJson(_prod(1))];
      await t.pumpWidget(_host(a, const ReadinessScreen()));
      await _settle(t);
      await t.ensureVisible(find.byKey(const Key('decision-luncurkan')));
      final onSel = t.widget<ChoiceChip>(find.byKey(const Key('decision-luncurkan'))).onSelected!;
      onSel(true);
      onSel(true); // a second press before the dialog is on screen
      await _settle(t);
      expect(find.byType(AlertDialog), findsOneWidget);
      await t.tap(find.text('Tetap pilih Luncurkan'));
      await closed(t);
      await t.ensureVisible(find.text('Catat keputusan'));
      await t.tap(find.text('Catat keputusan'));
      await t.pump();
      await t.tap(find.byType(PrimaryButton).last, warnIfMissed: false); // busy now: the label is a spinner
      await t.pump();
      expect(m.posts.length, 1);
      gate.complete();
      await _settle(t);
      expect(m.posts.length, 1);
    });

    testWidgets('F4: a retry after a lost reply reuses the same Idempotency-Key (no duplicate decision)', (t) async {
      _size(t, 390, 4000);
      final m = conflict();
      var first = true;
      final ok = m.onPost['$_base/decisions']!;
      m.onPost['$_base/decisions'] = (r) {
        if (first) {
          first = false;
          throw Exception('connection lost');
        }
        return ok(r);
      };
      await t.pumpWidget(_host(_app(m), const ReadinessScreen()));
      await _settle(t);
      await chip(t, 'tahan');
      await save(t);
      expect(find.textContaining('belum tercatat'), findsOneWidget);
      await save(t);
      expect(m.posts.length, 2);
      expect(m.posts[0].headers['Idempotency-Key'], isNotEmpty);
      expect(m.posts[1].headers['Idempotency-Key'], m.posts[0].headers['Idempotency-Key']);
      expect(find.textContaining('tercatat. Status kesiapan tidak berubah'), findsOneWidget);
    });

    testWidgets('F4: Save pressed twice while the conflict dialog is open is ignored (not read as Cancel); confirm saves once', (t) async {
      _size(t, 390, 4000);
      final m = conflict();
      final app = _app(m);
      await t.pumpWidget(_host(app, const ReadinessScreen()));
      await _settle(t);
      await chip(t, 'luncurkan');
      await t.tap(find.text('Tetap pilih Luncurkan'));
      await closed(t);
      m.gets['$_base/readiness'] = _readiness(status: 'Revisi Dulu', missing: ['Kriteria pemilik untuk versi ini']);
      app.reviewFor(app.products.first, 1).load();
      await _settle(t);
      await _settle(t);
      await t.ensureVisible(find.text('Catat keputusan'));
      final onSave = t.widget<PrimaryButton>(find.byType(PrimaryButton).last).onPressed!;
      onSave();
      onSave();
      await _settle(t);
      expect(find.byType(AlertDialog), findsOneWidget);
      expect(selected(t, 'luncurkan'), isTrue); // the second press did not cancel the choice
      await t.tap(find.text('Tetap pilih Luncurkan'));
      await closed(t);
      await _settle(t);
      expect(m.posts.length, 1);
      expect(m.gets['$_base/readiness'], isNotNull); // status untouched by saving
    });

    testWidgets('readiness reloaded with another status after confirming: the confirmation is evaluated again', (t) async {
      _size(t, 390, 4000);
      final m = conflict();
      final app = _app(m);
      await t.pumpWidget(_host(app, const ReadinessScreen()));
      await _settle(t);
      await chip(t, 'luncurkan');
      await t.tap(find.text('Tetap pilih Luncurkan'));
      await closed(t);
      m.gets['$_base/readiness'] = _readiness(status: 'Revisi Dulu', missing: ['Kriteria pemilik untuk versi ini']);
      app.reviewFor(app.products.first, 1).load();
      await _settle(t);
      await _settle(t);
      await save(t);
      expect(find.byType(AlertDialog), findsOneWidget); // still a conflict, and for another status: ask again
      expect(find.descendant(of: find.byType(AlertDialog), matching: find.textContaining('Revisi Dulu')), findsWidgets);
      expect(m.posts, isEmpty);
      await t.tap(find.text('Tetap pilih Luncurkan')); // asked again at save: confirming there saves, once
      await closed(t);
      await _settle(t);
      expect(m.posts.length, 1);
    });

    testWidgets('status became Siap Diluncurkan after confirming: no dialog, saved', (t) async {
      _size(t, 390, 4000);
      final m = conflict();
      final app = _app(m);
      await t.pumpWidget(_host(app, const ReadinessScreen()));
      await _settle(t);
      await chip(t, 'luncurkan');
      await t.tap(find.text('Tetap pilih Luncurkan'));
      await closed(t);
      m.gets['$_base/readiness'] = _readiness(status: 'Siap Diluncurkan');
      app.reviewFor(app.products.first, 1).load();
      await _settle(t);
      await _settle(t);
      await save(t);
      expect(find.byType(AlertDialog), findsNothing);
      expect(m.posts.length, 1);
    });

    testWidgets('aligned decision (Tahan dulu) saves directly: no dialog, one POST', (t) async {
      _size(t, 390, 4000);
      final m = conflict();
      await t.pumpWidget(_host(_app(m), const ReadinessScreen()));
      await _settle(t);
      await chip(t, 'tahan');
      expect(find.byType(AlertDialog), findsNothing);
      await save(t);
      expect(find.byType(AlertDialog), findsNothing);
      expect(m.posts.length, 1);
    });
  });

  testWidgets('desktop context panel shows the name of the version being viewed, not the latest', (t) async {
    _size(t, 1440, 900);
    final m = M()..defaults(versions: 2);
    m.gets['/businesses/b1/products/p1/versions'] = {'versions': [_ver(1)..['name'] = 'Nama versi satu', _ver(2)]};
    final app = _app(m, versions: 2);
    app.versionChoice['p1'] = 1;
    await app.analysisFor(app.products.first, 1).load();
    await t.pumpWidget(_host(app, Builder(builder: (c) => Scaffold(body: ContextPanel(app: AppScope.of(c))))));
    await _settle(t);
    expect(find.text('Nama versi satu'), findsOneWidget);
    expect(find.text('Pouch kabel lipat'), findsNothing);
    expect(find.text('v1'), findsOneWidget);
  });

  testWidgets('Konsultasi: per-version history, refs, insufficient question, 429 keeps draft; tab switch keeps both drafts', (t) async {
    _size(t, 390, 2400);
    final m = M()..defaults(versions: 2);
    m.gets['$_base/analysis-run'] = {'run_id': 'a1', 'status': 'selesai', 'mode': 'fixture', 'steps': [], 'mode_': 'x'};
    m.gets['/businesses/b1/products/p1/versions/2/analysis-run'] = {'run_id': 'a2', 'status': 'selesai', 'mode': 'fixture', 'steps': []};
    for (final n in [1, 2]) {
      m.gets['/businesses/b1/products/p1/versions/$n/competitors'] = {'offers': [], 'product': {}, 'research_failed': false};
      m.gets['/businesses/b1/products/p1/versions/$n/reactions'] = {'personas': [], 'origins': [], 'counts': {'Tertarik': 0, 'Ragu': 0, 'Menolak': 0, 'gagal': 0, 'menunggu': 0, 'total_persona': 0}};
    }
    m.gets['$_base/consultation'] = {'messages': [
      {'message_id': 'q1', 'seq': 1, 'role': 'owner', 'content': 'Mengapa Revisi Dulu?', 'refs': [], 'origin': null},
      {'message_id': 'a1', 'seq': 2, 'role': 'konsultan', 'content': 'Belum ada bukti tersimpan yang dapat dipakai untuk menjawab. Siapa calon pembeli utama?', 'refs': [], 'origin': 'Data Demo'},
      {'message_id': 'a2', 'seq': 3, 'role': 'konsultan', 'content': 'Menurut bukti: 1 dari 3 menolak.', 'refs': [{'type': 'reaksi', 'id': 'rx1', 'label': 'Tanggapan persona'}], 'origin': 'Data Demo'},
    ]};
    m.gets['/businesses/b1/products/p1/versions/2/consultation'] = {'messages': []};
    m.onPost['$_base/consultation/messages'] = (_) => _json({'message': 'Batas pertanyaan hari ini sudah tercapai.', 'code': 'chat_quota', 'limit': 10, 'reset_at': '2026-12-04T00:00:00+07:00'}, 429);
    final app = _app(m, versions: 2);
    app.versionChoice['p1'] = 1;
    await t.pumpWidget(_host(app, const ChatScreen(consult: true)));
    await _settle(t);
    expect(find.text('Mengapa Revisi Dulu?'), findsOneWidget);
    expect(find.text('Bukti belum cukup'), findsOneWidget); // insufficient answer: marked, and the specific question is in the text
    expect(find.textContaining('Siapa calon pembeli utama?'), findsOneWidget);
    expect(find.text('Data Demo'), findsWidgets);
    await t.tap(find.text('Tanggapan persona'));
    await _settle(t);
    expect(find.text('Teks asli tanggapan persona'), findsOneWidget);
    await t.tap(find.byTooltip('Tutup bukti'));
    await _settle(t);
    await t.pump(const Duration(milliseconds: 400));
    // draft kept across tab switch
    await t.enterText(find.byKey(const Key('consult-input')), 'draf konsultasi');
    await t.tap(find.text('Chatbot Persona'));
    await _settle(t);
    await t.tap(find.text('Konsultasi Bisnis'));
    await _settle(t);
    expect(find.text('draf konsultasi'), findsOneWidget);
    // 429: draft stays, reason shown
    await t.tap(find.byKey(const Key('consult-send')));
    await _settle(t);
    expect(find.textContaining('Batas pertanyaan hari ini'), findsWidgets);
    expect(find.text('draf konsultasi'), findsOneWidget);
    // another version has its own, empty history and does not show v1 messages
    app.chooseVersion('p1', 2);
    await _settle(t);
    expect(find.text('Mengapa Revisi Dulu?'), findsNothing);
    expect(find.textContaining('Belum ada percakapan untuk versi 2'), findsOneWidget);
  });

  testWidgets('S1 Konsultasi: backend facts, original ref text and Simulasi AI label; Idempotency-Key sent; a 502 keeps the text and reuses the key', (t) async {
    _size(t, 390, 2400);
    final m = M()..defaults();
    m.gets['$_base/analysis-run'] = {'run_id': 'a1', 'status': 'selesai', 'mode': 'live', 'steps': []};
    m.gets['$_base/competitors'] = {'offers': [], 'product': {}, 'research_failed': false};
    m.gets['$_base/reactions'] = {'personas': [], 'origins': [], 'counts': {'Tertarik': 0, 'Ragu': 0, 'Menolak': 0, 'gagal': 0, 'menunggu': 0, 'total_persona': 0}};
    var calls = 0;
    m.onPost['$_base/consultation/messages'] = (_) {
      calls++;
      if (calls == 1) return _json({'message': 'Layanan AI gagal secara teknis xyz-internal. Pesan Anda tidak terkirim dan kuota tidak terpakai.', 'code': 'provider_failed'}, 502);
      return _json({
        'user_message': {'message_id': 'u1', 'seq': 1},
        'reply': {
          'message_id': 'a1', 'seq': 2, 'role': 'konsultan', 'content': 'Persona cenderung menolak.', 'insufficient': false, 'label': 'Simulasi AI', 'origin': null,
          'refs': [{'type': 'reaksi', 'id': 'rx1', 'label': 'Tanggapan persona', 'text': 'Rina: Menolak. Terlalu mahal untuk anggaran harian.', 'quote': 'Rina: Menolak.'}],
          'facts': [{'key': 'persona', 'label': 'Reaksi persona (3 dinilai)', 'value': 'Menolak: 1, Ragu: 1, Tertarik: 1', 'origin': 'Simulasi AI', 'source': null}],
          'corrections': [], 'dropped_refs': 0,
        },
        'quota': {'limit': 10, 'used': 1, 'remaining': 9, 'reset_at': '2026-12-04T00:00:00+07:00', 'timezone': 'Asia/Jakarta'},
      }, 201);
    };
    final app = _app(m);
    app.versionChoice['p1'] = 1;
    await t.pumpWidget(_host(app, const ChatScreen(consult: true)));
    await _settle(t);
    await t.enterText(find.byKey(const Key('consult-input')), 'apa yang harus diubah?');
    await t.pump();
    await t.tap(find.byKey(const Key('consult-send')));
    await _settle(t);
    expect(find.textContaining('Jawaban belum dapat dibuat'), findsOneWidget); // short message
    expect(find.textContaining('xyz-internal'), findsNothing); // technical detail is not shown
    expect(find.text('apa yang harus diubah?'), findsOneWidget); // the text stays in the box
    await t.tap(find.byKey(const Key('consult-send')));
    await _settle(t);
    final keys = [for (final r in m.posts.where((r) => r.url.path.endsWith('/consultation/messages'))) r.headers['Idempotency-Key']];
    expect(keys.length, 2);
    expect(keys[0], isNotNull);
    expect(keys[0], keys[1]); // same question, same key: a lost reply is replayed, never duplicated
    expect(find.textContaining('Angka dari data sistem'), findsOneWidget);
    expect(find.textContaining('Menolak: 1, Ragu: 1, Tertarik: 1'), findsOneWidget);
    expect(find.textContaining('Terlalu mahal untuk anggaran harian.'), findsOneWidget); // the original text of the ref
    expect(find.text('Simulasi AI'), findsWidgets);
  });


  Map<String, dynamic> planJson() => {
        'label': 'Usulan eksperimen berdasarkan bukti versi ini, bukan fakta dan bukan perintah. Kamu yang memutuskan.',
        'steps': [
          {
            'step_id': 'uji_nyata', 'what': 'Catat uji nyata: tanyakan ke calon pembeli sungguhan, lalu catat hasilnya.',
            'why': '2 dari 3 persona ragu atau menolak (Simulasi AI); keberatan: "Terlalu mahal". Simulasi AI saja tidak cukup.',
            'measure': 'Jumlah peserta dan yang tertarik, dibanding kriteria.', 'source': 'kesiapan',
            'action': {'kind': 'real_test', 'label': 'Catat uji nyata'}, 'evidence': {'type': 'reaksi', 'id': 'rx1', 'label': 'Tanggapan persona'}
          },
          {
            'step_id': 'keberatan', 'what': 'Jawab keberatan utama, lalu analisis ulang.',
            'why': 'Keberatan harga (Simulasi AI) 11111111-1111-4111-8111-111111111111 {"x": 1}.', 'measure': 'Sikap persona yang sama pada analisis ulang.',
            'source': 'kesiapan', 'action': {'kind': 'edit_version', 'label': 'Edit versi ini'}, 'evidence': null
          },
        ],
      };

  testWidgets('U2 02.5: 1-3 steps with what / why / how to know, actions open the right screen, no recommendation needed, no UUID or JSON on screen', (t) async {
    _size(t, 390, 4000);
    final m = M()..defaults(); // no recommendation at all
    m.gets['$_base/action-plan'] = planJson();
    await t.pumpWidget(_host(_app(m), const ReadinessScreen()));
    await _settle(t);
    expect(find.text('Langkah berikutnya'), findsOneWidget);
    expect(find.textContaining('Usulan eksperimen'), findsOneWidget);
    expect(find.textContaining('1. Catat uji nyata'), findsOneWidget);
    expect(find.textContaining('2. Jawab keberatan utama'), findsOneWidget);
    expect(find.textContaining('Mengapa:', findRichText: true), findsNWidgets(2));
    expect(find.textContaining('Simulasi AI'), findsWidgets);
    expect(find.textContaining('Cara tahu hasilnya:', findRichText: true), findsNWidgets(2));
    final all = [for (final w in t.widgetList<Text>(find.byType(Text))) w.data ?? w.textSpan?.toPlainText() ?? ''].join(' | ');
    expect(RegExp(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}').hasMatch(all), isFalse);
    expect(all.contains('{"'), isFalse);
    // "Lihat bukti" opens the evidence of the first step
    await t.tap(find.text('Lihat bukti').first);
    await _settle(t);
    expect(find.text('Teks asli tanggapan persona'), findsOneWidget);
    await t.tap(find.byTooltip('Tutup bukti'));
    await _settle(t);
    // the first action opens the real-test panel
    await t.tap(find.text('Catat uji nyata').first);
    await _settle(t);
    expect(find.textContaining('Catat uji dengan calon pembeli'), findsOneWidget);
  });

  testWidgets('U2 02.5: "Edit versi ini" on a step opens the in-place edit of THIS version', (t) async {
    _size(t, 390, 4000);
    final m = M()..defaults();
    m.gets['$_base/action-plan'] = planJson();
    await t.pumpWidget(_host(_app(m), const ReadinessScreen()));
    await _settle(t);
    await t.tap(find.text('Edit versi ini'));
    await _settle(t);
    expect(find.text('Edit Versi V1'), findsWidgets);
  });

  testWidgets('U2 02.5: held attempt shows one plain sentence and Coba lagi, the steps stay', (t) async {
    _size(t, 390, 4000);
    final m = M()..defaults(rec: _recRun('ditahan', hold: 'Draf tidak dapat diterima: Keluaran model tidak memenuhi kontrak: Kutipan x tidak sama'));
    m.gets['$_base/action-plan'] = planJson();
    await t.pumpWidget(_host(_app(m), const ReadinessScreen()));
    await _settle(t);
    expect(find.textContaining('Percobaan terbaru gagal'), findsOneWidget);
    expect(find.textContaining('kontrak'), findsNothing);
    expect(find.text('Coba lagi (permintaan baru)'), findsOneWidget);
    expect(find.text('Langkah berikutnya'), findsOneWidget);
  });

  testWidgets('S1 02.5: the last successful recommendation is labelled and the failed newest attempt is separate with Coba lagi', (t) async {
    _size(t, 390, 4000);
    final pub = _recRun('diterbitkan', claims: [_claim(text: 'Klaim sah.')], reviews: [_review()]);
    final m = M()
      ..defaults(
          rec: _recRun('ditahan', id: 'rr2', hold: 'Keluaran model tidak memenuhi kontrak dan ditolak: harga_baru: Extra inputs are not permitted', latest: pub),
          readiness: _readiness(status: 'Siap Uji Pasar Terbatas', missing: [], reasons: []));
    await t.pumpWidget(_host(_app(m), const ReadinessScreen()));
    await _settle(t);
    expect(find.text('Rekomendasi terakhir berhasil'), findsOneWidget);
    expect(find.textContaining('Percobaan terbaru gagal'), findsOneWidget);
    expect(find.text('Rekomendasi terbit'), findsNothing); // never looks like a fresh publication
    expect(find.text('Coba lagi (permintaan baru)'), findsOneWidget);
    expect(find.text('Klaim sah.'), findsOneWidget);
    await t.pumpWidget(const SizedBox());

    final none = M()..defaults(rec: _recRun('ditahan', hold: 'Pemeriksaan Critic gagal'));
    await t.pumpWidget(_host(_app(none), const ReadinessScreen()));
    await _settle(t);
    expect(find.textContaining('Belum ada rekomendasi yang berhasil diterbitkan'), findsOneWidget);
    expect(find.text('Rekomendasi terakhir berhasil'), findsNothing);
    expect(find.text('Coba lagi (permintaan baru)'), findsOneWidget);
  });

  group('Bandingkan versi', () {
    Map<String, dynamic> side(String att, String reason, String id) => {'attitude': att, 'reason': reason, 'origin': 'Data Demo', 'reaction_id': id};
    Map<String, dynamic> cmp() => {
          'product_id': 'p1', 'from_version': 1, 'to_version': 2,
          'profile_differences': [
            {'field': 'price', 'old': '45000.00', 'new': '39000.00'}
          ],
          'origins': {'lama': ['Data Demo'], 'baru': ['Data Demo']},
          'summary': {'changed': 1, 'unchanged_rejections': 1, 'missing': 1},
          // deliberately out of order: the screen sorts by position
          'personas': [
            {'persona_id': 'p3', 'position': 3, 'profile': {'label': 'Dewi'}, 'old': side('Menolak', 'Terlalu besar', 'x3'), 'new': side('Menolak', 'Terlalu besar', 'y3'), 'missing': null,
              'attitude_changed': false, 'reason_changed': false, 'changed': false, 'unchanged_rejection': true},
            {'persona_id': 'p2', 'position': 2, 'profile': {'label': 'Bayu'}, 'old': side('Ragu', 'Anggaran di bawah Rp30.000', 'x2'), 'new': side('Tertarik', 'Harga turun mendekati anggaran', 'y2'), 'missing': null,
              'attitude_changed': true, 'reason_changed': true, 'changed': true, 'unchanged_rejection': false},
            {'persona_id': 'p1', 'position': 1, 'profile': {'label': 'Rina'}, 'old': side('Tertarik', 'Wajar', 'x1'), 'new': side('Tertarik', 'Wajar', 'y1'), 'missing': null,
              'attitude_changed': false, 'reason_changed': false, 'changed': false, 'unchanged_rejection': false},
            {'persona_id': 'p4', 'position': 4, 'profile': {'label': 'Agus'}, 'old': side('Ragu', 'Bahan?', 'x4'), 'new': null, 'missing': 'baru',
              'attitude_changed': false, 'reason_changed': false, 'changed': false, 'unchanged_rejection': false},
          ],
        };

    M mock() {
      final m = M()..defaults(versions: 2);
      m.gets['/businesses/b1/products/p1/compare'] = (http.Request r) {
        expect(r.url.queryParameters, {'from_version': '1', 'to_version': '2'});
        return _json(cmp());
      };
      return m;
    }

    testWidgets('stable order, profile differences first, changed-only highlight, unchanged rejection labelled, missing side marked; stacked on phone', (t) async {
      _size(t, 390, 4000);
      await t.pumpWidget(_host(_app(mock(), versions: 2), const CompareScreen(productId: 'p1')));
      await _settle(t);
      await t.pump(const Duration(seconds: 1));
      expect(find.textContaining('Perbedaan profil versi 1 ke versi 2'), findsOneWidget);
      expect(find.text('Rp39.000'), findsOneWidget);
      final ys = [for (final id in ['p1', 'p2', 'p3', 'p4']) t.getTopLeft(find.byKey(ValueKey('cmp-$id'))).dy];
      expect([...ys]..sort(), ys); // order by position, not by response order
      expect(find.text('Sikap berubah · Alasan berubah'), findsOneWidget);
      expect(find.text('Ragu → Tertarik'), findsOneWidget);
      expect(find.text('Anggaran di bawah Rp30.000'), findsOneWidget); // old text preserved
      expect(find.text('Harga turun mendekati anggaran'), findsOneWidget); // new text shown
      expect(find.text('Tidak berubah'), findsOneWidget);
      expect(find.text('Penolakan belum berubah'), findsOneWidget);
      expect(find.text('Tanggapan belum lengkap'), findsOneWidget);
      expect(find.textContaining('Belum ada tanggapan persona ini pada versi 2'), findsOneWidget);
      // phone: old above new
      final old = t.getTopLeft(find.text('Anggaran di bawah Rp30.000')).dy;
      final nw = t.getTopLeft(find.text('Harga turun mendekati anggaran')).dy;
      expect(old, lessThan(nw));
    });

    testWidgets('desktop: old and new side by side', (t) async {
      _size(t, 1440, 1400);
      await t.pumpWidget(_host(_app(mock(), versions: 2), const CompareScreen(productId: 'p1')));
      await _settle(t);
      await t.pump(const Duration(seconds: 1));
      final old = t.getTopLeft(find.text('Anggaran di bawah Rp30.000'));
      final nw = t.getTopLeft(find.text('Harga turun mendekati anggaran'));
      expect(nw.dx, greaterThan(old.dx + 100));
      expect((nw.dy - old.dy).abs(), lessThan(40));
    });

    testWidgets('only the changed card animates, once; evidence panel return does not replay; reduced motion shows the final state', (t) async {
      _size(t, 390, 4000);
      final app = _app(mock(), versions: 2);
      await t.pumpWidget(_host(app, const CompareScreen(productId: 'p1')));
      await t.pump();
      await t.pump(const Duration(milliseconds: 100));
      await t.pump(const Duration(milliseconds: 100));
      // mid-animation: the new side of the changed card is not fully opaque yet; unchanged cards are static
      double opacityOf(String text) => t.widgetList<Opacity>(find.ancestor(of: find.text(text), matching: find.byType(Opacity))).map((o) => o.opacity).fold(1.0, (a, b) => a < b ? a : b);
      expect(opacityOf('Harga turun mendekati anggaran'), lessThan(1.0));
      expect(opacityOf('Wajar'), 1.0);
      await t.pump(const Duration(seconds: 1));
      expect(opacityOf('Harga turun mendekati anggaran'), 1.0);
      // open and close the evidence panel: no replay
      await t.tap(find.text('Bukti versi 2').first);
      await _settle(t);
      await t.tap(find.byTooltip('Tutup bukti'));
      await _settle(t);
      await t.pump(const Duration(milliseconds: 400));
      expect(FocusManager.instance.primaryFocus?.debugLabel, 'evidence-origin');
      expect(opacityOf('Harga turun mendekati anggaran'), 1.0);
      expect(app.compareFor(app.products.first).played, {'1-2-p2'});
      // reduced motion: final state at once
      await t.pumpWidget(const SizedBox());
      final app2 = _app(mock(), versions: 2);
      await t.pumpWidget(_host(app2, const CompareScreen(productId: 'p1'), reduced: true));
      await t.pump();
      await t.pump(const Duration(milliseconds: 50));
      expect(opacityOf('Harga turun mendekati anggaran'), 1.0);
      expect(find.text('Sikap berubah · Alasan berubah'), findsOneWidget); // change is stated in text, not only motion
    });
  });

  group('T4b koreksi', () {
    testWidgets('a Data Aktual test below the criteria says it does not meet them (status unchanged)', (t) async {
      _size(t, 390, 3000);
      final m = M()..defaults();
      m.gets['$_base/criteria'] = {'criteria': [{'criteria_id': 'c1', 'min_participants': 10, 'min_interested_share': '0.600', 'note': null, 'recorded_at': '2026-12-03T08:00:00+07:00'}]};
      m.gets['$_base/real-tests'] = {'tests': [{'test_id': 't1', 'origin': 'Data Aktual', 'observed_on': '2026-12-03', 'participants': 20, 'interested': 4, 'notes': null}]};
      await t.pumpWidget(_host(_app(m, demo: false), const ReadinessScreen()));
      await _settle(t);
      await t.tap(find.text('Catat Uji Nyata'));
      await _settle(t);
      await t.ensureVisible(find.textContaining('Belum memenuhi kriteria'));
      expect(find.textContaining('Belum memenuhi kriteria: 20% tertarik, kriteria minimal 60%'), findsOneWidget);
    });

    Map<String, dynamic> cmpFor(int f, int t, {String reason = 'Wajar'}) => {
          'product_id': 'p1', 'from_version': f, 'to_version': t, 'profile_differences': [],
          'origins': {'lama': ['Data Demo'], 'baru': ['Data Demo']},
          'summary': {'changed': 0, 'unchanged_rejections': 0, 'missing': 0},
          'personas': [
            {'persona_id': 'p1', 'position': 1, 'profile': {'label': 'Rina'},
              'old': {'attitude': 'Tertarik', 'reason': 'Wajar', 'origin': 'Data Demo', 'reaction_id': 'x'},
              'new': {'attitude': 'Tertarik', 'reason': reason, 'origin': 'Data Demo', 'reaction_id': 'y'}, 'missing': null,
              'attitude_changed': false, 'reason_changed': false, 'changed': false, 'unchanged_rejection': false}
          ],
        };

    testWidgets('reopening the compare screen refetches (a re-analysed v2 is not stale)', (t) async {
      _size(t, 390, 4000);
      final m = M()..defaults(versions: 2);
      var n = 0;
      m.gets['/businesses/b1/products/p1/compare'] = (http.Request r) => _json(cmpFor(1, 2, reason: 'Jawaban ke-${++n}'));
      final app = _app(m, versions: 2);
      await t.pumpWidget(_host(app, const CompareScreen(productId: 'p1')));
      await _settle(t);
      expect(find.text('Jawaban ke-1'), findsOneWidget);
      await t.pumpWidget(const SizedBox());
      await t.pumpWidget(_host(app, const CompareScreen(productId: 'p1')));
      await _settle(t);
      expect(n, 2);
      expect(find.text('Jawaban ke-2'), findsOneWidget);
    });

    test('a version picked while loading is not ignored', () async {
      final m = M()..defaults(versions: 3);
      m.gets['/businesses/b1/products/p1/compare'] = (http.Request r) =>
          _json(cmpFor(int.parse(r.url.queryParameters['from_version']!), int.parse(r.url.queryParameters['to_version']!)));
      final app = _app(m, versions: 3);
      final ctl = app.compareFor(app.products.first);
      final first = ctl.load(1, 2);
      final second = ctl.load(2, 3);
      await Future.wait([first, second]);
      expect([ctl.from, ctl.to, ctl.data!['to_version']], [2, 3, 3]);
    });

    test('decision links to the recommendation that is shown (latest_published), not the failed newer run', () async {
      final old = _recRun('diterbitkan', id: 'rrOld');
      final m = M()..defaults(rec: _recRun('gagal', id: 'rrNew', latest: old));
      m.onPost['$_base/decisions'] = (r) => _json({'decision_id': 'd1'}, 201);
      m.gets['$_base/decisions'] = {'decisions': []};
      final app = _app(m);
      final c = app.reviewFor(app.products.first, 1);
      await c.load();
      await c.addDecision('Tahan dulu', null);
      expect((jsonDecode(m.posts.last.body) as Map)['rec_run_id'], 'rrOld');
    });

    testWidgets('compare screen shows business name and the Data Demo marker', (t) async {
      _size(t, 390, 4000);
      final m = M()..defaults(versions: 2);
      m.gets['/businesses/b1/products/p1/compare'] = (http.Request r) => _json(cmpFor(1, 2));
      await t.pumpWidget(_host(_app(m, versions: 2), const CompareScreen(productId: 'p1')));
      await _settle(t);
      expect(find.text('Usaha Demo'), findsOneWidget);
      expect(find.text('Data Demo'), findsWidgets);
    });
  });

  testWidgets('no overflow at 390 and text scale 1.3 on 02.5 with a long published recommendation', (t) async {
    _size(t, 390, 4000);
    final claims = [_claim(text: 'Teks klaim yang cukup panjang untuk menguji pembungkusan baris pada layar ponsel dengan skala teks besar.', orig: 'Teks awal panjang yang berbeda', corr: 'Koreksi panjang', reason: 'Alasan panjang', lowered: true)];
    final m = M()..defaults(rec: _recRun('diterbitkan', claims: claims, reviews: [_review()]), readiness: _readiness(status: 'Siap Uji Pasar Terbatas', missing: ['Uji nyata']));
    final app = _app(m);
    await t.pumpWidget(AppScope(
        state: app,
        child: MaterialApp(
            navigatorKey: rootNavigatorKey,
            theme: buildTheme(),
            builder: (c, ww) => MediaQuery(data: MediaQuery.of(c).copyWith(textScaler: const TextScaler.linear(1.3)), child: ww!),
            home: const ReadinessScreen())));
    await _settle(t);
    expect(t.takeException(), isNull);
  });
}

void priceTests() {
  test('price with unit does not double "per"', () {
    expect(priceWithUnit('45000.00', 'per buah'), 'Rp45.000 per buah');
    expect(priceWithUnit('45000.00', 'bulan'), 'Rp45.000 / bulan');
  });
}
