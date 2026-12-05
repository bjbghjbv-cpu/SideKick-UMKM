// ignore_for_file: curly_braces_in_flow_control_structures
import 'dart:async';
import 'dart:convert';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';
import 'package:sidekick_app/core/analysis.dart';
import 'package:sidekick_app/core/api.dart';
import 'package:sidekick_app/core/app_state.dart';
import 'package:sidekick_app/core/models.dart';
import 'package:sidekick_app/core/nav.dart';
import 'package:sidekick_app/core/storage.dart';
import 'package:sidekick_app/core/theme.dart';
import 'package:sidekick_app/screens/analysis.dart';
import 'package:sidekick_app/screens/chat.dart';
import 'package:sidekick_app/screens/reactions.dart';
import 'package:sidekick_app/ui/mascot.dart';

http.Response _json(Object o, [int s = 200]) =>
    http.Response(jsonEncode(o), s, headers: {'content-type': 'application/json; charset=utf-8'});

final _prod = {
  'product_id': 'p1', 'business_id': 'b1', 'version_count': 1,
  'latest_version': {
    'version_id': 'v1', 'version_no': 1, 'product_id': 'p1', 'stage': 'Prarilis', 'name': 'Pouch kabel lipat',
    'description': 'd', 'industry': 'Ritel/D2C', 'price': '45000.00', 'currency': 'IDR', 'unit': 'per buah',
    'target': 't', 'variants': []
  },
};

Map<String, dynamic> _run(String status, {List<Map<String, dynamic>> steps = const [], String mode = 'fixture', bool canRetry = false, String? reason}) => {
      'run_id': 'r1', 'status': status, 'mode': mode, 'steps': steps, 'completed_steps': steps.where((s) => s['status'] == 'selesai').length,
      'total_steps': 7, 'failure_reason': reason, 'can_retry': canRetry, 'retry_action': 'x', 'is_current': true,
    };

Map<String, dynamic> _persona(int i, String attitude, {String state = 'selesai'}) => {
      'persona_id': 'pe$i', 'position': i, 'profile': {'label': 'Persona $i', 'occupation': 'Kerja', 'age': 20 + i},
      'state': state, 'attitude': state == 'selesai' ? attitude : null, 'reason': state == 'selesai' ? 'Alasan $i' : null,
      'quote': null, 'assumption': null, 'evidence_ids': state == 'selesai' ? ['e1'] : [], 'origin': 'Data Demo',
      'failure_reason': state == 'gagal' ? 'model gagal' : null,
    };

final _offers = [
  {'evidence_id': 'e1', 'name': 'Organizer saku', 'origin': 'Data Demo', 'verification_label': 'Data Demo: contoh tetap, bukan pencarian',
   'origin_price': '90000', 'size': '3', 'unit': 'pcs', 'normalized_price': '30000.00', 'normalized_unit': 'pcs', 'included': true,
   'exclusion_reason': null, 'benefit': 'Tiga kantong', 'accessed_at': '2026-11-20T09:00:00+07:00'},
  {'evidence_id': 'e2', 'name': 'Tas gadget', 'origin': 'Data Demo', 'verification_label': 'Data Demo: contoh tetap, bukan pencarian',
   'origin_price': '60000', 'size': null, 'unit': null, 'normalized_price': null, 'normalized_unit': null, 'included': false,
   'exclusion_reason': 'ukuran tidak dicantumkan', 'benefit': null, 'accessed_at': '2026-11-20T09:00:00+07:00'},
];

class Srv {
  Map<String, dynamic>? run;
  Map<String, dynamic> compsExtra = {};
  List<Map<String, dynamic>> personas = [];
  final posts = <http.Request>[];
  Map<String, dynamic> Function(http.Request)? startReply;
  Map<String, dynamic> quota = {'limit': 10, 'used': 0, 'remaining': 10, 'reset_at': '2026-12-04T00:00:00+07:00', 'timezone': 'Asia/Jakarta'};
  final msgs = <String, List<Map<String, dynamic>>>{};
  int sendStatus = 201;
  int n = 0;
  Completer<void>? gate;
  late final client = MockClient((req) async {
    final path = req.url.path;
    const base = '/businesses/b1/products/p1/versions/1';
    if (req.method == 'GET') {
      if (path == '/businesses/b1/products/p1/versions') return _json({'versions': [_prod['latest_version']]});
      if (path == '$base/analysis-run') return run == null ? _json({'message': 'Belum ada', 'code': 'no_run'}, 404) : _json(run!);
      if (path == '$base/competitors') return _json({'offers': _offers, 'product': {'price': '45000.00', 'unit': 'per buah', 'normalized_price': '45000.00', 'normalized_unit': 'buah'},
        'comparison': {'low': '30000.00', 'high': '35000.00', 'indicative': true, 'note': 'Hanya satu pembanding sepadan.'}, 'limits': 'Contoh terbatas', 'research_failed': false, ...compsExtra});
      if (path == '$base/reactions') {
        int c(String a) => personas.where((p) => p['attitude'] == a).length;
        return _json({'personas': personas, 'origins': ['Data Demo'],
          'counts': {'Tertarik': c('Tertarik'), 'Ragu': c('Ragu'), 'Menolak': c('Menolak'), 'gagal': personas.where((p) => p['state'] == 'gagal').length, 'menunggu': 0, 'total_persona': personas.length}});
      }
      if (path == '/businesses/b1/chat-quota') return _json(quota);
      if (path == '$base/hypotheses') return _json({'hypotheses': []});
      if (path.endsWith('/interview')) {
        final pid = path.split('/').reversed.elementAt(1);
        return _json({'messages': msgs[pid] ?? []});
      }
      if (path.startsWith('/businesses/b1/evidence/')) {
        return _json({'evidence_id': 'e1', 'origin': 'Data Demo', 'kind': 'penawaran', 'verification': 'data_demo', 'verification_label': 'Data Demo: contoh tetap',
          'source_ref': 'https://contoh.example.com/x', 'observed_at': '2026-11-20', 'snippet': 'Set isi 3 pcs Rp90.000'});
      }
    } else {
      posts.add(req);
      if (path == '$base/analysis-runs') {
        await gate?.future;
        final r = startReply!(req);
        run = r;
        return _json(r, 202);
      }
      if (path.endsWith('/interview/messages')) {
        if (sendStatus == 429) return _json({'message': 'Batas pertanyaan hari ini sudah tercapai.', 'code': 'chat_quota', 'limit': 10, 'reset_at': '2026-12-04T00:00:00+07:00'}, 429);
        if (sendStatus != 201) return _json({'message': 'Layanan AI gagal. Kuota tidak terpakai.', 'code': 'provider_failed'}, sendStatus);
        final pid = path.split('/').reversed.elementAt(2);
        final text = (jsonDecode(req.body) as Map)['message'];
        final l = msgs.putIfAbsent(pid, () => []);
        l.add({'message_id': 'm${++n}', 'seq': l.length + 1, 'role': 'owner', 'content': text, 'evidence_ids': [], 'origin': null});
        l.add({'message_id': 'm${++n}', 'seq': l.length + 1, 'role': 'persona', 'content': 'Jawab $text', 'evidence_ids': [], 'origin': 'Data Demo'});
        quota = {...quota, 'used': (quota['used'] as int) + 1, 'remaining': (quota['remaining'] as int) - 1};
        return _json({'user_message': l[l.length - 2], 'reply': l.last, 'quota': quota}, 201);
      }
    }
    return _json({'message': 'x'}, 404);
  });
}

AppState _app(Srv s) {
  final a = AppState(api: ApiClient(client: s.client, baseUrl: 'http://t'), store: MemoryStore())..api.token = 't';
  a.business = Business('b1', 'Usaha Demo', 1, 1, isDemo: true);
  a.businesses = [a.business!];
  a.products = [Product.fromJson(_prod)];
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
}

final _doneSteps = [
  {'step': 'riset', 'status': 'selesai'},
  {'step': 'kohort', 'status': 'selesai'},
  for (var i = 1; i <= 2; i++) {'step': 'persona:pe$i', 'status': 'selesai'},
];

void main() {
  testWidgets('no provider: honest not-configured state, no sample results, way back, retry uses a new key', (t) async {
    _size(t, 390, 1400);
    final s = Srv()
      ..startReply = (_) => _run('gagal', steps: [{'step': 'layanan', 'status': 'gagal', 'detail': 'x'}], reason: 'Layanan analisis belum dikonfigurasi. Hubungi administrator.');
    final app = _app(s);
    await t.pumpWidget(_host(app, const CompetitorScreen()));
    await _settle(t);
    s.gate = Completer();
    await t.tap(find.text('Uji versi ini'));
    await t.pump();
    await t.tap(find.byType(FilledButton).first, warnIfMissed: false); // double click while the first call is in flight
    s.gate!.complete();
    await _settle(t);
    expect(s.posts.length, 1, reason: 'double click sends one request');
    final k1 = s.posts.first.headers['Idempotency-Key'];
    expect(k1, isNotNull);
    expect(find.textContaining('belum dikonfigurasi'), findsWidgets);
    expect(find.text('Lihat atau ubah profil produk'), findsOneWidget);
    expect(find.text('Organizer saku'), findsNothing);
    expect(find.textContaining('Pembanding ('), findsNothing);
    await t.tap(find.text('Coba lagi'));
    await _settle(t);
    expect(s.posts.length, 2);
    expect(s.posts.last.headers['Idempotency-Key'], isNot(k1), reason: 'a retry after a failed start renews the key');
  });

  testWidgets('results: own price, origin labels, exclusion reason, verification, indicative range only from API', (t) async {
    _size(t, 390, 2400);
    final s = Srv()..run = _run('selesai', steps: _doneSteps);
    await t.pumpWidget(_host(_app(s), const CompetitorScreen()));
    await _settle(t);
    expect(find.text('Organizer saku'), findsOneWidget);
    expect(find.text('Data Demo'), findsWidgets);
    expect(find.textContaining('Tidak dibandingkan: ukuran tidak dicantumkan'), findsOneWidget);
    expect(find.textContaining('Data Demo: contoh tetap'), findsWidgets);
    expect(find.text('Indikatif'), findsOneWidget);
    expect(find.textContaining('Satu pembanding sepadan'), findsOneWidget);
    expect(find.textContaining('4 dari 7 langkah selesai'), findsOneWidget);
    expect(find.textContaining('%'), findsNothing);
  });

  testWidgets('evidence: phone sheet and wide panel close with focus back on the opener', (t) async {
    _size(t, 390, 2400);
    final s = Srv()..run = _run('selesai', steps: _doneSteps);
    await t.pumpWidget(_host(_app(s), const CompetitorScreen()));
    await _settle(t);
    await t.tap(find.text('Lihat bukti').first);
    await _settle(t);
    expect(find.text('Set isi 3 pcs Rp90.000'), findsOneWidget);
    await t.tap(find.byTooltip('Tutup bukti'));
    await _settle(t);
    await t.pump(const Duration(milliseconds: 400));
    expect(FocusManager.instance.primaryFocus?.debugLabel, 'evidence-origin');
    // wide: beside the content, Escape closes
    _size(t, 1440, 900);
    await t.pumpWidget(_host(_app(s), const CompetitorScreen()));
    await _settle(t);
    await t.tap(find.text('Lihat bukti').first);
    await _settle(t);
    expect(find.text('Set isi 3 pcs Rp90.000'), findsOneWidget);
    expect(find.byType(BottomSheet), findsNothing);
    await t.sendKeyEvent(LogicalKeyboardKey.escape);
    await _settle(t);
    expect(find.text('Set isi 3 pcs Rp90.000'), findsNothing);
    expect(FocusManager.instance.primaryFocus?.debugLabel, 'evidence-origin');
  });

  testWidgets('reactions: counts equal cards, rejection and failed persona visible, per-persona retry', (t) async {
    _size(t, 390, 3000);
    final s = Srv()
      ..run = _run('sebagian', steps: _doneSteps, canRetry: true)
      ..personas = [_persona(1, 'Tertarik'), _persona(2, 'Ragu'), _persona(3, 'Menolak'), _persona(4, 'Ragu'), _persona(5, '', state: 'gagal')];
    final app = _app(s);
    await t.pumpWidget(_host(app, const ReactionsScreen()));
    await _settle(t);
    expect(find.text('4 persona menanggapi'), findsOneWidget);
    expect(find.text('1 Tertarik · 2 Ragu · 1 Menolak'), findsOneWidget);
    expect(find.byKey(const ValueKey('persona-pe3')), findsOneWidget); // rejection always visible
    expect(find.text('Alasan 3'), findsOneWidget);
    expect(find.text('Wawancarai persona ini'), findsNWidgets(4));
    expect(find.textContaining('Tanggapan persona ini gagal'), findsOneWidget);
    expect(find.byWidgetPredicate((w) => w is Key == false && w.key is ValueKey && '${w.key}'.contains('persona-pe')), findsNWidgets(5));
    final order = [for (var i = 1; i <= 5; i++) t.getTopLeft(find.byKey(ValueKey('persona-pe$i'))).dy];
    expect(order, [...order]..sort(), reason: 'stable position order');
    s.run = _run('berjalan');
    await t.tap(find.text('Coba lagi persona ini'));
    await _settle(t);
    final body = jsonDecode(s.posts.last.body) as Map;
    expect(body['persona_id'], 'pe5');
  });

  testWidgets('chat: two persona histories and drafts are isolated; quota shown; draft survives a failed send', (t) async {
    _size(t, 390, 2000);
    final s = Srv()
      ..run = _run('selesai', steps: _doneSteps)
      ..personas = [_persona(1, 'Tertarik'), _persona(2, 'Menolak')];
    final app = _app(s);
    await t.pumpWidget(_host(app, const ChatScreen(personaId: 'pe1')));
    await _settle(t);
    expect(find.textContaining('Persona 1 · status awal: Tertarik'), findsOneWidget);
    expect(find.textContaining('Sisa 10 dari 10 pertanyaan hari ini'), findsOneWidget);
    await t.enterText(find.byKey(const Key('chat-input')), 'Halo satu');
    await t.pump();
    await t.tap(find.byKey(const Key('chat-send')));
    await _settle(t);
    expect(find.text('Jawab Halo satu'), findsOneWidget);
    expect(find.textContaining('Sisa 9 dari 10'), findsOneWidget);
    // draft for persona 1, then switch to persona 2
    await t.enterText(find.byKey(const Key('chat-input')), 'draf satu');
    await t.tap(find.widgetWithText(ChoiceChip, 'Persona 2'));
    await _settle(t);
    expect(find.textContaining('Persona 2 · status awal: Menolak'), findsOneWidget);
    expect(find.text('Jawab Halo satu'), findsNothing);
    expect(find.text('draf satu'), findsNothing);
    await t.enterText(find.byKey(const Key('chat-input')), 'draf dua');
    await t.pump();
    s.sendStatus = 502;
    await t.tap(find.byKey(const Key('chat-send')));
    await _settle(t);
    expect(find.textContaining('Kuota tidak terpakai'), findsWidgets);
    expect(find.text('draf dua'), findsOneWidget, reason: 'failed send keeps the text');
    await t.tap(find.widgetWithText(ChoiceChip, 'Persona 1'));
    await _settle(t);
    expect(find.text('Jawab Halo satu'), findsOneWidget);
    expect(find.text('draf satu'), findsOneWidget);
    expect(app.chatFor(app.products.first, 1, 'pe1').messages.length, 2);
    expect(app.chatFor(app.products.first, 1, 'pe2').messages.length, 0);
  });

  testWidgets('chat: exhausted quota blocks sending; 429 shows reset and keeps the draft', (t) async {
    _size(t, 390, 2000);
    final s = Srv()
      ..run = _run('selesai', steps: _doneSteps)
      ..personas = [_persona(1, 'Tertarik')]
      ..sendStatus = 429;
    final app = _app(s);
    await t.pumpWidget(_host(app, const ChatScreen(personaId: 'pe1')));
    await _settle(t);
    await t.enterText(find.byKey(const Key('chat-input')), 'pertanyaan');
    await t.pump();
    await t.tap(find.byKey(const Key('chat-send')));
    await _settle(t);
    expect(find.textContaining('Batas pertanyaan hari ini habis'), findsOneWidget);
    expect(find.text('pertanyaan'), findsOneWidget);
    expect(t.widget<IconButton>(find.byKey(const Key('chat-send'))).onPressed, isNull);
  });

  testWidgets('personal mode: sending is blocked and explained', (t) async {
    _size(t, 390, 2000);
    final s = Srv()
      ..run = _run('selesai', steps: _doneSteps, mode: 'personal')
      ..personas = [_persona(1, 'Ragu')];
    await t.pumpWidget(_host(_app(s), const ChatScreen(personaId: 'pe1')));
    await _settle(t);
    expect(find.textContaining('mode pribadi'), findsOneWidget);
    await t.enterText(find.byKey(const Key('chat-input')), 'x');
    await t.pump();
    expect(t.widget<IconButton>(find.byKey(const Key('chat-send'))).onPressed, isNull);
  });

  test('success is acknowledged only when this controller saw the run finish; never replayed', () async {
    final s = Srv()..run = _run('berjalan', steps: [_doneSteps.first]);
    final app = _app(s);
    final ctl = AnalysisCtl(app, 'p1', 1, pollEvery: const Duration(milliseconds: 20));
    ctl.attach();
    await Future<void>.delayed(const Duration(milliseconds: 5));
    expect(ctl.mascot, 'thinking');
    s.run = _run('selesai', steps: _doneSteps);
    await Future<void>.delayed(const Duration(milliseconds: 120));
    expect(ctl.mascot, 'success');
    var celebrations = 0;
    ctl.addListener(() => ctl.celebrating ? celebrations++ : null);
    await Future<void>.delayed(const Duration(milliseconds: 3400));
    expect(ctl.mascot, 'idle');
    // leaving and returning (same cached controller, or a fresh one) does not replay it
    ctl.detach();
    ctl.attach();
    await Future<void>.delayed(const Duration(milliseconds: 100));
    expect(ctl.mascot, 'idle');
    final fresh = AnalysisCtl(app, 'p1', 1);
    fresh.attach();
    await Future<void>.delayed(const Duration(milliseconds: 100));
    expect(fresh.mascot, 'idle');
    expect(celebrations, 0);
    ctl.close();
    fresh.close();
  });

  test('F1: polling stops once the run is failed, and the retry action is offered', () async {
    final s = Srv()..run = _run('berjalan', steps: [_doneSteps.first]);
    final ctl = AnalysisCtl(_app(s), 'p1', 1, pollEvery: const Duration(milliseconds: 20));
    ctl.attach();
    await Future<void>.delayed(const Duration(milliseconds: 60));
    expect(ctl.pollingActive, isTrue);
    s.run = _run('gagal', canRetry: true, reason: 'Proses analisis berhenti sebelum selesai');
    await Future<void>.delayed(const Duration(milliseconds: 120));
    expect(ctl.pollingActive, isFalse);
    expect(ctl.status, 'gagal');
    expect(ctl.run!['can_retry'], true);
    ctl.close();
  });

  test('F1: polling gives up when the server keeps reporting running past the bound', () async {
    final s = Srv()..run = _run('berjalan', steps: [_doneSteps.first]);
    final ctl = AnalysisCtl(_app(s), 'p1', 1, pollEvery: const Duration(milliseconds: 20), maxPoll: const Duration(milliseconds: 100));
    ctl.attach();
    await Future<void>.delayed(const Duration(milliseconds: 400));
    expect(ctl.pollingActive, isFalse);
    expect(ctl.pollGaveUp, isTrue);
    expect(ctl.loadError, contains('belum selesai'));
    ctl.close();
  });

  test('leaving and returning resumes the same run: no second POST', () async {
    final s = Srv()..run = _run('berjalan', steps: [_doneSteps.first]);
    final app = _app(s);
    final a = app.analysisFor(app.products.first);
    a.attach();
    a.detach();
    final b = app.analysisFor(app.products.first);
    expect(identical(a, b), isTrue);
    b.attach();
    await Future<void>.delayed(const Duration(milliseconds: 50));
    expect(s.posts, isEmpty);
    expect(b.run!['run_id'], 'r1');
    b.close();
  });

  testWidgets('reduced motion: thinking mascot does not loop; normal motion does', (t) async {
    await t.pumpWidget(MaterialApp(builder: (c, w) => MediaQuery(data: MediaQuery.of(c).copyWith(disableAnimations: true), child: w!), home: const Mascot(state: MascotState.thinking)));
    await t.pumpAndSettle(); // would time out if a repeating animation were running
    await t.pumpWidget(const SizedBox());
    await t.pumpWidget(const MaterialApp(home: Mascot(state: MascotState.thinking)));
    await t.pump();
    await t.pump(const Duration(milliseconds: 100));
    expect(t.binding.hasScheduledFrame, isTrue);
    await t.pumpWidget(const SizedBox());
  });

  testWidgets('text scale 1.3 on 390 wide: no overflow on results and chat', (t) async {
    _size(t, 390, 2400);
    final s = Srv()
      ..run = _run('selesai', steps: _doneSteps)
      ..personas = [_persona(1, 'Tertarik'), _persona(2, 'Menolak')];
    final app = _app(s);
    Widget scaled(Widget w) => AppScope(
        state: app,
        child: MaterialApp(
            navigatorKey: rootNavigatorKey,
            theme: buildTheme(),
            builder: (c, ww) => MediaQuery(data: MediaQuery.of(c).copyWith(textScaler: const TextScaler.linear(1.3)), child: ww!),
            home: w));
    await t.pumpWidget(scaled(const CompetitorScreen()));
    await _settle(t);
    expect(t.takeException(), isNull);
    await t.pumpWidget(scaled(const ReactionsScreen()));
    await _settle(t);
    expect(t.takeException(), isNull);
    await t.pumpWidget(scaled(const ChatScreen(personaId: 'pe1')));
    await _settle(t);
    expect(t.takeException(), isNull);
  });

  testWidgets('U5 02.2 mascot follows the real run: queued/running = magnifier loop, failed = sad, found = points, loop stops when it ends', (t) async {
    _size(t, 390, 2400);
    for (final (status, want, loops) in [('antre', MascotState.thinking, true), ('berjalan', MascotState.thinking, true), ('gagal', MascotState.error, false), ('selesai', MascotState.idle, false)]) {
      final s = Srv()..run = _run(status, steps: status == 'selesai' ? _doneSteps : const []);
      await t.pumpWidget(_host(_app(s), const CompetitorScreen()));
      await t.pump();
      await t.pump(const Duration(milliseconds: 50));
      await t.pump(const Duration(milliseconds: 50));
      final m = t.widgetList<Mascot>(find.byType(Mascot)).where((x) => x.size == 88);
      expect(m.length, 1, reason: status);
      expect(m.single.state, want, reason: status);
      await t.pump(const Duration(milliseconds: 600));
      expect(t.binding.transientCallbackCount > 0, loops, reason: '$status: loop only while the request runs');
      await t.pumpWidget(const SizedBox());
    }
  });

  testWidgets('U5 02.2 a failed research step (can retry) = sad Kiki; an empty result = confused Kiki, not sad', (t) async {
    _size(t, 390, 2400);
    for (final (extra, want) in [
      ({'research_status': 'fetch_failed', 'research_failed': true, 'research_message': 'Halaman tidak dapat diambil.', 'offers': <Object>[]}, MascotState.error),
      ({'research_status': 'failed', 'research_failed': true, 'offers': <Object>[]}, MascotState.error),
      ({'research_status': 'none_verified', 'research_failed': false, 'offers': <Object>[]}, MascotState.needsEvidence),
    ]) {
      final s = Srv()
        ..run = _run('sebagian', steps: _doneSteps, canRetry: true)
        ..compsExtra = extra;
      await t.pumpWidget(_host(_app(s), const CompetitorScreen()));
      await t.pump();
      await t.pump(const Duration(milliseconds: 100));
      await t.pump(const Duration(milliseconds: 100));
      final m = t.widgetList<Mascot>(find.byType(Mascot)).where((x) => x.size == 88);
      expect(m.single.state, want, reason: '${extra['research_status']}');
      await t.pumpWidget(const SizedBox());
    }
  });
}
