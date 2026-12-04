import 'dart:math' as math;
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
import 'package:sidekick_app/core/review.dart';
import 'package:sidekick_app/screens/readiness.dart';
import 'package:sidekick_app/core/storage.dart';
import 'package:sidekick_app/core/theme.dart';
import 'package:sidekick_app/main.dart';
import 'package:sidekick_app/screens/profile.dart';
import 'package:sidekick_app/screens/daily.dart';
import 'package:sidekick_app/screens/intro.dart';
import 'package:sidekick_app/ui/widgets.dart';
import 'package:sidekick_app/ui/mascot.dart';

http.Response _json(Object o, [int s = 200]) =>
    http.Response(jsonEncode(o), s, headers: {'content-type': 'application/json; charset=utf-8'});

class Fake {
  final calls = <http.Request>[];
  Map<String, dynamic>? draft;
  Completer<void>? gate;
  late final client = MockClient((req) async {
    calls.add(req);
    final path = req.url.path;
    if (req.method == 'POST' && path == '/auth/login') return _json({'message': 'Email atau kata sandi salah.'}, 401);
    if (path.endsWith('/product-draft')) return req.method == 'GET' ? _json({'data': draft}) : _json({'saved': true});
    if (req.method == 'POST' && path.endsWith('/products')) {
      await gate?.future;
      return _json({'product_id': 'p1', 'version_count': 1, 'latest_version': {}}, 201);
    }
    if (path.endsWith('/products')) return _json({'products': []});
    if (path == '/businesses/b1') return _json({'business_id': 'b1', 'name': 'Usaha Uji', 'product_count': 0, 'product_limit': 1});
    return _json({'message': 'x'}, 404);
  });
  int get productPosts => calls.where((r) => r.method == 'POST' && r.url.path.endsWith('/products')).length;
}

AppState _state(Fake f, {bool intro = true}) {
  final st = AppState(api: ApiClient(client: f.client, baseUrl: 'http://t'), store: MemoryStore());
  if (intro) (st.store as MemoryStore).data['intro_seen'] = '1';
  return st;
}

void _phone(WidgetTester t) {
  t.view.physicalSize = const Size(780, 3600);
  t.view.devicePixelRatio = 2;
  addTearDown(t.view.reset);
}

Widget _host(AppState s, Widget home) => AppScope(
    state: s, child: MaterialApp(navigatorKey: rootNavigatorKey, theme: buildTheme(), home: home));

AppState _signedIn(Fake f) {
  final s = _state(f)..api.token = 't';
  s.business = Business('b1', 'Usaha Uji', 0, 1);
  s.ownerName = 'Pemilik';
  return s;
}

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

void main() {
  test('U4a theme tokens come from the high-fidelity Figma file', () {
    expect(Tok.green, const Color(0xFF1E9E55)); // hijau/600
    expect(Tok.ink, const Color(0xFF3B2A20)); // teks/utama
    expect(Tok.canvas, const Color(0xFFFBF4E8)); // latar/kanvas
    expect(Tok.rButton, 14);
    expect(Tok.rCard, 20);
    final th = buildTheme();
    expect(th.colorScheme.primary, Tok.green);
    expect(th.scaffoldBackgroundColor, Tok.canvas);
    final min = th.filledButtonTheme.style!.minimumSize!.resolve({})!;
    expect(min.height, greaterThanOrEqualTo(48)); // touch target kept
    expect(buttonStyle(filled: true, glass: true).minimumSize!.resolve({})!.height, 52); // Figma Tombol
  });

  test('U4b contrast: small text >= 4.5:1 on every surface, input and radio lines >= 3:1', () {
    double lum(Color c) {
      double f(double v) => v <= .03928 ? v / 12.92 : math.pow((v + .055) / 1.055, 2.4).toDouble();
      return .2126 * f(c.r) + .7152 * f(c.g) + .0722 * f(c.b);
    }
    double ratio(Color a, Color b) {
      final x = lum(a), y = lum(b);
      return (math.max(x, y) + .05) / (math.min(x, y) + .05);
    }
    for (final bg in [Tok.white, Tok.canvas, Tok.mint, Tok.surface2, Tok.group]) {
      for (final fg in [Tok.hint, Tok.sub, Tok.ink, Tok.greenText]) {
        expect(ratio(fg, bg), greaterThanOrEqualTo(4.5), reason: 'text ${fg.toARGB32().toRadixString(16)} on ${bg.toARGB32().toRadixString(16)}');
      }
    }
    for (final bg in [Tok.white, Tok.canvas]) {
      expect(ratio(Tok.inputLine, bg), greaterThanOrEqualTo(3.0));
    }
    expect(buildTheme().inputDecorationTheme.enabledBorder!.borderSide.color, Tok.inputLine);
  });

  test('U4b 02.5 Kiki pose per status: trophy only for Siap Diluncurkan with a recorded real test', () {
    ({MascotState state, String pose}) pose({String status = 'Siap Uji Pasar Terbatas', bool running = false, bool celebrating = false, bool missing = false, bool test = false, RecView view = RecView.published, bool plan = false}) =>
        readinessMascot(running: running, celebrating: celebrating, status: status, hasMissing: missing, hasRealTest: test, view: view, hasPlan: plan);
    expect(pose(running: true).state, MascotState.thinking); // magnifier while running
    expect(pose(celebrating: true).state, MascotState.success);
    expect(pose(status: 'Siap Diluncurkan', test: true).pose, 'piala');
    expect(pose(status: 'Siap Diluncurkan', test: false).pose, isNot('piala'), reason: 'no real test: no trophy');
    expect(pose(status: 'Siap Diluncurkan', test: true, missing: true).pose, isNot('piala'));
    expect(pose(status: 'Siap Uji Pasar Terbatas', test: true).pose, isNot('piala'), reason: 'persona support alone never earns the trophy');
    expect(pose(status: 'Revisi Dulu').pose, 'senang'); // supportive
    expect(pose(view: RecView.needsData).state, MascotState.needsEvidence); // empty result: confused
    expect(pose(plan: true).pose, 'menunjuk'); // pointing at the priority step
    expect(Mascot.assetFor(pose(plan: true).state, 'menunjuk'), 'assets/mascot/kiki_menunjuk.png');
    expect(pose().pose, 'duduk');
  });

  testWidgets('onboarding: Lewati goes to login in one action', (t) async {
    _phone(t);
    final f = Fake();
    final s = _state(f, intro: false);
    await s.bootstrap();
    await t.pumpWidget(SidekickApp(state: s));
    await t.pump();
    expect(find.text('Kenalan dengan Kiki'), findsOneWidget);
    await t.tap(find.text('Lewati'));
    await t.pumpAndSettle();
    expect(find.text('Keputusan usaha, lebih yakin.'), findsOneWidget);
    expect((s.store as MemoryStore).data['intro_seen'], '1');
  });

  testWidgets('login error keeps the email', (t) async {
    _phone(t);
    final s = _state(Fake());
    await s.bootstrap();
    await t.pumpWidget(SidekickApp(state: s));
    await t.pump();
    await t.enterText(find.byKey(const Key('login-email')), 'budi@contoh.id');
    await t.enterText(find.byKey(const Key('login-password')), 'salah-salah');
    await t.tap(find.widgetWithText(FilledButton, 'Masuk')); // the segment label "Masuk" is not the submit button
    await t.pumpAndSettle();
    expect(find.text('Email atau kata sandi salah.'), findsOneWidget);
    expect(find.widgetWithText(TextField, 'budi@contoh.id'), findsOneWidget);
  });

  testWidgets('profile validation blocks submit and names the fields', (t) async {
    _phone(t);
    final f = Fake();
    await t.pumpWidget(_host(_signedIn(f), const ProfileScreen(stage: stageIdea)));
    await t.pumpAndSettle();
    await t.ensureVisible(find.text('Simpan dan Lanjut'));
    await t.tap(find.text('Simpan dan Lanjut'));
    await t.pump();
    expect(find.text('Wajib diisi'), findsNWidgets(5)); // name, description, price, unit, target
    expect(find.text('Pilih salah satu sektor'), findsOneWidget);
    await _fillValid(t);
    await _type(t, 'f-price', '-5');
    await t.ensureVisible(find.text('Simpan dan Lanjut'));
    await t.tap(find.text('Simpan dan Lanjut'));
    await t.pump();
    expect(find.text('Tidak boleh negatif'), findsOneWidget);
    expect(f.productPosts, 0);
    await t.pumpAndSettle();
  });

  testWidgets('draft is restored into the form', (t) async {
    _phone(t);
    final f = Fake()
      ..draft = {'name': 'Pouch kabel lipat', 'industry': 'Ritel/D2C', 'price': '45000', 'unit': 'per buah', 'target': 'Komuter', 'description': 'Saku', 'variants': ['Hitam']};
    await t.pumpWidget(_host(_signedIn(f), const ProfileScreen(stage: stageIdea)));
    await t.pumpAndSettle();
    expect(find.text('Draf terakhir dipulihkan. Periksa lalu lanjutkan.'), findsOneWidget);
    expect(find.widgetWithText(TextField, 'Pouch kabel lipat'), findsOneWidget);
    expect(find.widgetWithText(TextField, '45000'), findsOneWidget);
    expect(find.text('Hitam'), findsOneWidget);
  });

  testWidgets('double tap sends one create request with an Idempotency-Key', (t) async {
    _phone(t);
    final f = Fake()..gate = Completer<void>();
    await t.pumpWidget(_host(_signedIn(f), const ProfileScreen(stage: stageIdea)));
    await t.pumpAndSettle();
    await _fillValid(t);
    await t.ensureVisible(find.text('Simpan dan Lanjut'));
    await t.tap(find.text('Simpan dan Lanjut'));
    await t.tap(find.text('Simpan dan Lanjut'), warnIfMissed: false);
    await t.pump(const Duration(milliseconds: 100));
    expect(f.productPosts, 1);
    final post = f.calls.firstWhere((r) => r.method == 'POST' && r.url.path.endsWith('/products'));
    expect(post.headers['Idempotency-Key'], isNotEmpty);
    expect(jsonDecode(post.body)['price'], '45000');
    f.gate!.complete();
    await t.pumpAndSettle();
    expect(find.text('Perbandingan Pesaing'), findsWidgets); // 02.2 placeholder, honest about not being built
  });

  testWidgets('mascot greets once per session across rebuild and revisit', (t) async {
    final s = _state(Fake());
    var n = 0;
    await t.pumpWidget(_host(s, StatefulBuilder(builder: (c, set) => Column(children: [
          const Mascot(greet: true),
          TextButton(onPressed: () => set(() => n++), child: Text('rebuild $n')),
          TextButton(onPressed: () => Navigator.of(c).push(MaterialPageRoute(builder: (_) => const Scaffold(body: Mascot(greet: true)))), child: const Text('buka')),
        ]))));
    await t.pumpAndSettle();
    expect(s.greetCount, 1);
    await t.tap(find.textContaining('rebuild'));
    await t.pumpAndSettle();
    await t.tap(find.text('buka'));
    await t.pumpAndSettle();
    Navigator.of(t.element(find.byType(Mascot))).pop();
    await t.pumpAndSettle();
    await t.tap(find.text('buka'));
    await t.pumpAndSettle();
    expect(s.greetCount, 1);
  });

  testWidgets('U5 onboarding 01.1: Kiki enters once; returning to the screen or rebuilding does not replay it', (t) async {
    _phone(t);
    final s = _state(Fake(), intro: false);
    await t.pumpWidget(_host(s, const IntroScreen()));
    t.takeException(); // the test font is wider than Inter: the sample card on 01.1 overflows 12 px only here
    Opacity op() => t.widget<Opacity>(find.descendant(of: find.byType(Mascot), matching: find.byType(Opacity)));
    expect(op().opacity, lessThan(.2));
    await t.pump(const Duration(milliseconds: 400));
    expect(op().opacity, 1);
    final ctx = t.element(find.byType(IntroScreen));
    Navigator.of(ctx).push(MaterialPageRoute(builder: (_) => const Scaffold(body: Text('layar lain'))));
    await t.pumpAndSettle();
    Navigator.of(ctx).pop();
    await t.pump();
    t.takeException();
    expect(op().opacity, 1, reason: 'back on the screen: no new fade-in');
    await t.tap(find.text('Lanjutkan'));
    await t.pump();
    t.takeException();
    t.takeException();
    expect(op().opacity, lessThan(.2), reason: 'a new onboarding page enters once');
    await t.pumpAndSettle();
    t.takeException();
  });

  testWidgets('reduced motion swaps pose instantly, normal motion crossfades', (t) async {
    final s = _state(Fake());
    for (final reduced in [true, false]) {
      var st = MascotState.idle;
      late StateSetter set;
      await t.pumpWidget(_host(s, MediaQuery(
          data: MediaQueryData(disableAnimations: reduced),
          child: StatefulBuilder(builder: (c, ss) {
            set = ss;
            return Mascot(state: st);
          }))));
      await t.pump();
      set(() => st = MascotState.success);
      await t.pump();
      final both = find.byKey(const ValueKey('assets/mascot/kiki_senang.png')).evaluate().isNotEmpty;
      expect(find.byKey(const ValueKey('assets/mascot/kiki_gembira.png')), findsOneWidget);
      expect(both, !reduced, reason: 'reduced=$reduced');
      await t.pumpAndSettle();
      await t.pumpWidget(const SizedBox());
    }
  });

  test('price parsing and rupiah formatting', () {
    expect(parsePrice('45.000'), '45000');
    expect(parsePrice('Rp 45000,5'), '45000.5');
    expect(parsePrice('abc'), isNull);
    expect(rupiah('45000.00'), 'Rp45.000');
    expect(rupiah('32000.50'), 'Rp32.000,5');
  });

  test('U4c Kiki pose per state: waiting import/analysis = magnifier, empty = confused, saved = happy, failed = sad; Ringkasan Harian', () {
    expect(statePose(StateKind.loading), 'kaca_pembesar');
    expect(statePose(StateKind.empty), 'bingung');
    expect(statePose(StateKind.success), 'gembira');
    expect(statePose(StateKind.failed), 'sedih');
    expect(dailyPose(loaded: false, loading: true, failed: false, actions: 0), 'kaca_pembesar');
    expect(dailyPose(loaded: false, loading: false, failed: true, actions: 0), 'sedih');
    expect(dailyPose(loaded: true, loading: false, failed: false, actions: 0), 'bingung');
    expect(dailyPose(loaded: true, loading: false, failed: false, actions: 2), 'menunjuk');
  });

  testWidgets('U4c StateCard shows the pose asset of its state, the message once, and Coba lagi only when failed', (t) async {
    var retried = 0;
    for (final k in StateKind.values) {
      await t.pumpWidget(MaterialApp(theme: buildTheme(), home: Scaffold(body: StateCard(kind: k, title: 'Judul ${k.name}', body: 'Isi ${k.name}', action: k == StateKind.failed ? () => retried++ : null))));
      final m = t.widget<Mascot>(find.byType(Mascot));
      expect(Mascot.assetFor(m.state, m.idlePose), 'assets/mascot/kiki_${statePose(k)}.png');
      expect(find.text('Isi ${k.name}'), findsOneWidget);
      expect(find.text('Coba lagi'), k == StateKind.failed ? findsOneWidget : findsNothing);
      if (k == StateKind.failed) await t.tap(find.text('Coba lagi'));
    }
    expect(retried, 1);
  });

}
