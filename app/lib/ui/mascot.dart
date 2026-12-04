import 'dart:math' as math;

import 'package:material_ui/material_ui.dart';

import '../core/app_state.dart';

/// thinking = a request is really running (loop); success / needsEvidence / error / pointing / supportive / trophy = one short gesture.
enum MascotState { idle, thinking, success, needsEvidence, error, pointing, supportive, trophy }

enum _Gesture { none, bounce, lift, point, confuse, sag, support }

/// Motion spec (U5). Poses are flat PNGs, so the whole image moves: translate 4-8 px, tilt <= 4 deg, scale <= 1.04.
/// One-shot gestures 280-350 ms (envelope sin(pi t) = ease in and out); working loop = tilt +-3 deg, 2 s period, only while
/// the state is [MascotState.thinking]; entrance (opt-in) = fade + rise 6 px, 300 ms, easeOutCubic.
const mascotGestureMs = {
  _Gesture.bounce: 320, _Gesture.lift: 350, _Gesture.point: 280, _Gesture.confuse: 350, _Gesture.sag: 350, _Gesture.support: 350,
};
const mascotEnterMs = 300;
const mascotLoopHalfPeriodMs = 1000; // reverse repeat -> 2 s full period
const _loopAngle = 3 * math.pi / 180;

/// One mascot driven by state. The box is a constant [size] square (motion never moves the layout), ignores pointer input and is
/// hidden from semantics (decorative: status is always in text). MediaQuery.disableAnimations -> static pose, no controller runs.
/// A widget rebuild never replays anything; only [enter]/[playOnMount] at first mount, a state change, [greet] (once per session) or a new [pulse].
class Mascot extends StatefulWidget {
  const Mascot({super.key, this.state = MascotState.idle, this.size = 120, this.idlePose = 'senang', this.greet = false, this.enter = false, this.playOnMount = false, this.pulse = 0});
  final MascotState state;
  final double size;

  /// Kiki pose for the idle state (assets/mascot/kiki_POSE.png): gembira, senang, duduk, menunjuk, piala, kotak_roti, sedih.
  final String idlePose;
  final bool greet;

  /// Fade in and rise once when first shown.
  final bool enter;

  /// Play this state's gesture at first mount (use for a result that has just arrived, not for a restored screen).
  final bool playOnMount;

  /// Changing this value plays one gesture (e.g. a new reply arrived).
  final int pulse;

  static String assetFor(MascotState s, String idlePose) => switch (s) {
        MascotState.idle => 'assets/mascot/kiki_$idlePose.png',
        MascotState.thinking => 'assets/mascot/kiki_kaca_pembesar.png',
        MascotState.success => 'assets/mascot/kiki_gembira.png',
        MascotState.needsEvidence => 'assets/mascot/kiki_bingung.png',
        MascotState.error => 'assets/mascot/kiki_sedih.png',
        MascotState.pointing => 'assets/mascot/kiki_menunjuk.png',
        MascotState.supportive => 'assets/mascot/kiki_senang.png',
        MascotState.trophy => 'assets/mascot/kiki_piala.png',
      };

  static _Gesture _gestureOf(MascotState s) => switch (s) {
        MascotState.success => _Gesture.bounce,
        MascotState.trophy => _Gesture.lift,
        MascotState.needsEvidence => _Gesture.confuse,
        MascotState.error => _Gesture.sag,
        MascotState.pointing => _Gesture.point,
        MascotState.supportive => _Gesture.support,
        _ => _Gesture.none,
      };

  @override
  State<Mascot> createState() => _MascotState();
}

class _MascotState extends State<Mascot> with TickerProviderStateMixin {
  late final AnimationController _c = AnimationController(vsync: this); // gesture (0..1) or loop (0..1..0)
  late final AnimationController _in = AnimationController(vsync: this, duration: const Duration(milliseconds: mascotEnterMs), value: 1);
  _Gesture _g = _Gesture.none;
  bool _reduced = false, _started = false;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _reduced = MediaQuery.disableAnimationsOf(context);
    if (_reduced) {
      _c.stop();
      _c.value = 0;
      _in.value = 1;
      return;
    }
    if (_started) return;
    _started = true;
    if (widget.enter) _in.forward(from: 0);
    if (widget.state == MascotState.thinking) {
      _loop();
    } else if (widget.greet && AppScope.read(context).consumeGreeting()) {
      _play(_Gesture.bounce);
    } else if (widget.playOnMount) {
      _play(Mascot._gestureOf(widget.state));
    }
  }

  @override
  void didUpdateWidget(Mascot old) {
    super.didUpdateWidget(old);
    if (_reduced) return;
    if (old.state != widget.state) {
      if (widget.state == MascotState.thinking) {
        _loop();
      } else {
        _play(Mascot._gestureOf(widget.state)); // also stops a running loop
      }
    } else if (old.pulse != widget.pulse && widget.state != MascotState.thinking) {
      _play(Mascot._gestureOf(widget.state) == _Gesture.none ? _Gesture.support : Mascot._gestureOf(widget.state));
    }
  }

  void _loop() {
    _g = _Gesture.none;
    _c.repeat(reverse: true, period: const Duration(milliseconds: mascotLoopHalfPeriodMs));
  }

  void _play(_Gesture g) {
    _c.stop();
    _c.value = 0;
    _g = g;
    if (g == _Gesture.none) return;
    _c.duration = Duration(milliseconds: mascotGestureMs[g]!);
    _c.forward(from: 0);
  }

  @override
  void dispose() {
    _c.dispose();
    _in.dispose();
    super.dispose();
  }

  // (dx, dy, rotation, scale) for the current controller value
  (double, double, double, double) _xform() {
    final t = _c.value;
    if (widget.state == MascotState.thinking) return (0, 0, (Curves.easeInOut.transform(t) - .5) * 2 * _loopAngle, 1);
    final e = math.sin(math.pi * t);
    return switch (_g) {
      _Gesture.bounce => (0, -6 * e, 0, 1 + .04 * e),
      _Gesture.lift => (0, -8 * e, 0, 1 + .04 * e),
      _Gesture.point => (6 * e, 0, 0, 1),
      _Gesture.confuse => (0, 0, .06 * math.sin(2 * math.pi * t) * (1 - t), 1),
      _Gesture.sag => (0, 4 * e, -.035 * e, 1),
      _Gesture.support => (0, -4 * e, 0, 1 + .03 * e),
      _Gesture.none => (0, 0, 0, 1),
    };
  }

  @override
  Widget build(BuildContext context) {
    final asset = Mascot.assetFor(widget.state, widget.idlePose);
    final reduced = MediaQuery.disableAnimationsOf(context);
    return IgnorePointer(
      child: ExcludeSemantics(
        child: SizedBox(
          width: widget.size,
          height: widget.size,
          child: AnimatedBuilder(
            animation: Listenable.merge([_c, _in]),
            builder: (_, child) {
              final (dx, dy, rot, s) = reduced ? (0.0, 0.0, 0.0, 1.0) : _xform();
              final enter = reduced ? 1.0 : Curves.easeOutCubic.transform(_in.value);
              return Opacity(
                opacity: enter,
                child: Transform.translate(
                  offset: Offset(dx, dy + 6 * (1 - enter)),
                  child: Transform.rotate(angle: rot, child: Transform.scale(scale: s, child: child)),
                ),
              );
            },
            child: AnimatedSwitcher(
              duration: reduced ? Duration.zero : const Duration(milliseconds: 250),
              child: Image.asset(asset, key: ValueKey(asset), width: widget.size, height: widget.size, fit: BoxFit.contain),
            ),
          ),
        ),
      ),
    );
  }
}
