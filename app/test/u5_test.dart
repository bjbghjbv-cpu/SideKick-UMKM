import 'dart:async';
import 'dart:math' as math;

import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:sidekick_app/ui/mascot.dart';
import 'package:sidekick_app/ui/widgets.dart';

Widget _app(Widget child, {bool reduced = false}) => MaterialApp(
    builder: (c, w) => MediaQuery(data: MediaQuery.of(c).copyWith(disableAnimations: reduced), child: w!), home: Scaffold(body: Center(child: child)));

Finder get _m => find.byType(Mascot);
double _opacity(WidgetTester t) => t.widget<Opacity>(find.descendant(of: _m, matching: find.byType(Opacity))).opacity;
double _angle(WidgetTester t) => t.widget<Transform>(find.descendant(of: _m, matching: find.byType(Transform)).at(1)).transform.getRotation().entry(1, 0).abs();

void main() {
  testWidgets('enter: fades in over ~300 ms once; a rebuild does not replay it', (t) async {
    late StateSetter set;
    var n = 0;
    await t.pumpWidget(_app(StatefulBuilder(builder: (c, s) {
      set = s;
      return Column(children: [const Mascot(enter: true), Text('$n')]);
    })));
    expect(_opacity(t), lessThan(.2));
    await t.pump(const Duration(milliseconds: 150));
    expect(_opacity(t), allOf(greaterThan(.3), lessThan(1)));
    await t.pump(const Duration(milliseconds: 200));
    expect(_opacity(t), 1);
    set(() => n++);
    await t.pump();
    expect(_opacity(t), 1);
    expect(t.binding.transientCallbackCount, 0);
  });

  testWidgets('working loop: tilt stays within 3 degrees, runs only while thinking, stops on idle and on dispose', (t) async {
    late StateSetter set;
    var st = MascotState.idle;
    await t.pumpWidget(_app(StatefulBuilder(builder: (c, s) {
      set = s;
      return Mascot(state: st);
    })));
    await t.pump();
    expect(t.binding.transientCallbackCount, 0);
    set(() => st = MascotState.thinking);
    var maxA = 0.0;
    for (var i = 0; i < 40; i++) {
      await t.pump(const Duration(milliseconds: 100));
      maxA = math.max(maxA, _angle(t));
    }
    expect(maxA, greaterThan(.03)); // it really moves
    expect(maxA, lessThanOrEqualTo(3 * math.pi / 180 + .002));
    expect(t.binding.transientCallbackCount, greaterThan(0));
    set(() => st = MascotState.idle); // run finished or failed
    await t.pump();
    await t.pump(const Duration(milliseconds: 400)); // pose crossfade
    expect(t.binding.transientCallbackCount, 0);
    set(() => st = MascotState.thinking);
    await t.pump(const Duration(milliseconds: 100));
    expect(t.binding.transientCallbackCount, greaterThan(0));
    await t.pumpWidget(const SizedBox()); // leaving the screen
    expect(t.binding.transientCallbackCount, 0);
  });

  testWidgets('a gesture plays once per state change, within 350 ms, and a rebuild with the same state does not replay it', (t) async {
    late StateSetter set;
    var st = MascotState.idle;
    await t.pumpWidget(_app(StatefulBuilder(builder: (c, s) {
      set = s;
      return Mascot(state: st);
    })));
    for (final s in [MascotState.success, MascotState.pointing, MascotState.needsEvidence, MascotState.error, MascotState.supportive, MascotState.trophy]) {
      set(() => st = s);
      await t.pump();
      await t.pump(const Duration(milliseconds: 100));
      expect(t.binding.transientCallbackCount, greaterThan(0), reason: '$s starts a gesture');
      await t.pump(const Duration(milliseconds: 400));
      expect(t.binding.transientCallbackCount, 0, reason: '$s is over after 350 ms + crossfade');
      set(() {}); // rebuild, same state
      await t.pump();
      expect(t.binding.transientCallbackCount, 0, reason: '$s does not replay on rebuild');
    }
  });

  testWidgets('a restored state does not play; playOnMount plays once; pulse plays one gesture', (t) async {
    await t.pumpWidget(_app(const Mascot(state: MascotState.success)));
    await t.pump(const Duration(milliseconds: 50));
    expect(t.binding.transientCallbackCount, 0);
    await t.pumpWidget(const SizedBox());
    await t.pumpWidget(_app(const Mascot(state: MascotState.error, playOnMount: true)));
    await t.pump(const Duration(milliseconds: 50));
    expect(t.binding.transientCallbackCount, greaterThan(0));
    await t.pumpAndSettle();
    await t.pumpWidget(const SizedBox());
    late StateSetter set;
    var p = 0;
    await t.pumpWidget(_app(StatefulBuilder(builder: (c, s) {
      set = s;
      return Mascot(pulse: p);
    })));
    await t.pump(const Duration(milliseconds: 50));
    expect(t.binding.transientCallbackCount, 0);
    set(() => p = 1);
    await t.pump(const Duration(milliseconds: 100));
    expect(t.binding.transientCallbackCount, greaterThan(0));
    await t.pumpAndSettle();
  });

  testWidgets('reduced motion: no ticker for loop, enter or gesture; static pose in place', (t) async {
    late StateSetter set;
    var st = MascotState.thinking;
    await t.pumpWidget(_app(StatefulBuilder(builder: (c, s) {
      set = s;
      return Mascot(state: st, enter: true, playOnMount: true);
    }), reduced: true));
    await t.pump(const Duration(milliseconds: 100));
    expect(t.binding.transientCallbackCount, 0);
    expect(_opacity(t), 1);
    expect(_angle(t), 0);
    set(() => st = MascotState.success);
    await t.pump(const Duration(milliseconds: 100));
    expect(t.binding.transientCallbackCount, 0);
    expect(find.byKey(const ValueKey('assets/mascot/kiki_gembira.png')), findsOneWidget);
  });

  testWidgets('the mascot box keeps its size in every state, mid-animation too', (t) async {
    late StateSetter set;
    var st = MascotState.idle;
    await t.pumpWidget(_app(StatefulBuilder(builder: (c, s) {
      set = s;
      return Mascot(state: st, size: 88);
    })));
    for (final s in MascotState.values) {
      set(() => st = s);
      for (var i = 0; i < 4; i++) {
        await t.pump(const Duration(milliseconds: 90));
        expect(t.getSize(_m), const Size(88, 88), reason: '$s');
      }
    }
  });

  testWidgets('decorative: ignores pointer, hidden from semantics; a button under it stays clickable while it moves', (t) async {
    final sem = t.ensureSemantics();
    var taps = 0;
    await t.pumpWidget(_app(Stack(alignment: Alignment.center, children: [
      TextButton(onPressed: () => taps++, child: const Text('Aksi di bawah')),
      const Mascot(state: MascotState.thinking, size: 200),
    ])));
    await t.pump(const Duration(milliseconds: 300));
    expect(t.widget<IgnorePointer>(find.descendant(of: _m, matching: find.byType(IgnorePointer)).first).ignoring, isTrue);
    expect(t.widget<ExcludeSemantics>(find.descendant(of: _m, matching: find.byType(ExcludeSemantics)).first).excluding, isTrue);
    expect(find.bySemanticsLabel(RegExp('Kiki')), findsNothing);
    await t.tap(find.text('Aksi di bawah'));
    expect(taps, 1);
    sem.dispose();
    await t.pumpWidget(const SizedBox());
  });

  testWidgets('a dialog is operable (focus + tap) while the mascot behind it is gesturing', (t) async {
    late BuildContext ctx;
    String? picked;
    await t.pumpWidget(_app(Builder(builder: (c) {
      ctx = c;
      return const Mascot(state: MascotState.thinking);
    })));
    unawaited(showDialog<void>(context: ctx, builder: (c) => AlertDialog(content: const Text('Keputusan bertentangan'), actions: [TextButton(autofocus: true, onPressed: () { picked = 'ok'; Navigator.pop(c); }, child: const Text('Lanjutkan'))])));
    await t.pump(const Duration(milliseconds: 100));
    await t.pump(const Duration(milliseconds: 300));
    expect(t.binding.transientCallbackCount, greaterThan(0)); // mascot still animating
    final fc = FocusManager.instance.primaryFocus!.context!;
    expect(find.ancestor(of: find.byElementPredicate((e) => e == fc), matching: find.byType(AlertDialog)), findsOneWidget); // focus is inside the dialog
    await t.tap(find.text('Lanjutkan'));
    await t.pump(const Duration(milliseconds: 300));
    expect(picked, 'ok');
    await t.pumpWidget(const SizedBox());
  });

  testWidgets('StateCard: loading loops (thinking), failed = sad pose, success = happy pose', (t) async {
    await t.pumpWidget(_app(const Column(children: [
      StateCard(kind: StateKind.loading, title: 'a'),
      StateCard(kind: StateKind.failed, title: 'b'),
      StateCard(kind: StateKind.success, title: 'c'),
      StateCard(kind: StateKind.empty, title: 'd'),
    ])));
    await t.pump(const Duration(milliseconds: 50));
    expect([for (final m in t.widgetList<Mascot>(_m)) m.state], [MascotState.thinking, MascotState.error, MascotState.success, MascotState.needsEvidence]);
    await t.pumpWidget(const SizedBox());
  });

  testWidgets('timing (deterministic pump): enter opacity 0/100/200/350 ms; success lift peaks about 6 px then returns; working tilt is bounded', (t) async {
    late StateSetter set;
    var st = MascotState.idle;
    await t.pumpWidget(_app(StatefulBuilder(builder: (c, s) {
      set = s;
      return Mascot(state: st, enter: true);
    })));
    final op = <double>[_opacity(t)];
    for (final d in [100, 100, 150]) {
      await t.pump(Duration(milliseconds: d));
      op.add(_opacity(t)); // 0, 100, 200, 350 ms
    }
    expect(op[0], 0);
    expect(op[1], closeTo(.703, .02));
    expect(op[2], closeTo(.963, .02));
    expect(op[3], 1);
    double dy() => t.widget<Transform>(find.descendant(of: _m, matching: find.byType(Transform)).at(0)).transform.getTranslation().y;
    set(() => st = MascotState.success);
    await t.pump();
    final ys = <double>[];
    for (final d in [100, 100, 150]) {
      await t.pump(Duration(milliseconds: d));
      ys.add(dy());
    }
    expect(ys[0], allOf(lessThan(-3), greaterThan(-6.01))); // 100 ms into a 320 ms lift
    expect(ys.map((y) => y.abs()).reduce(math.max), lessThanOrEqualTo(8));
    await t.pump(const Duration(milliseconds: 400));
    expect(dy(), closeTo(0, 1e-6)); // settled
    expect(t.binding.transientCallbackCount, 0);
    await t.pumpWidget(const SizedBox());
  });
}
