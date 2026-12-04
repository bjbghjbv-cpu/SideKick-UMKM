import 'package:material_ui/material_ui.dart';

import '../core/app_state.dart';
import '../core/theme.dart';
import '../ui/mascot.dart';
import '../ui/widgets.dart';

class _Page {
  const _Page(this.title, this.body, this.cta, this.progress);
  final String title, body, cta;
  final double progress; // Figma progress bar fill: 93/350, 186/296, 280/296
}

const _pages = [
  _Page('Kenalan dengan Kiki', 'Teman bisnis yang membaca data usahamu dan memberi saran harian. Keputusan tetap di tanganmu.', 'Lanjutkan', .27),
  _Page('Uji ide sebelum produksi', 'Bandingkan dengan pesaing dan dengarkan calon pembeli simulasi AI, sebelum keluar modal.', 'Lanjutkan', .63),
  _Page('Rayakan langkah kecil', 'Ulasan, penjualan, dan stok dirangkum jadi tindakan. Usahamu tumbuh sedikit demi sedikit.', 'Mulai Sekarang', .95),
];

const _frameTops = [Color(0xFFBFE9CF), Color(0xFFCDEFD8), Color(0xFFCDEFD8)]; // 01.1, 01.2, 01.3 gradient starts

/// 01.1-01.3. "Lewati" (and the last button) finish onboarding in one action; Back steps to the previous page.
class IntroScreen extends StatefulWidget {
  const IntroScreen({super.key});
  @override
  State<IntroScreen> createState() => _IntroScreenState();
}

class _IntroScreenState extends State<IntroScreen> {
  int _i = 0;

  void _finish() => AppScope.read(context).markIntroSeen();

  @override
  Widget build(BuildContext context) {
    final p = _pages[_i];
    final last = _i == _pages.length - 1;
    return PopScope(
      canPop: _i == 0,
      onPopInvokedWithResult: (didPop, _) {
        if (!didPop) setState(() => _i--);
      },
      child: Scaffold(
        backgroundColor: Tok.white,
        body: Backdrop(
          top: _frameTops[_i],
          bottom: const Color(0xFFF8FCF9),
          child: SafeArea(child: Center(child: LayoutBuilder(builder: (context, c) {
            final wide = c.maxWidth >= Tok.phoneBreakpoint;
            final topBar = _TopBar(page: _i, progress: p.progress, flush: wide, onBack: () => setState(() => _i--));
            final text = Padding(
              padding: EdgeInsets.fromLTRB(wide ? 0 : 28, 0, wide ? 0 : 28, Tok.s16),
              child: Align(
                alignment: Alignment.centerLeft,
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Semantics(header: true, child: Text(p.title, style: tsDisplay(wide ? 40 : 28))),
                  const SizedBox(height: Tok.s8),
                  Text(p.body, style: ts(wide ? 18 : 16, FontWeight.w400, Tok.sub)),
                ]),
              ),
            );
            final actions = Column(mainAxisSize: MainAxisSize.min, children: [
              Padding(
                padding: EdgeInsets.fromLTRB(wide ? 0 : 24, 4, wide ? 0 : 24, 0),
                child: PrimaryButton(p.cta, trailing: Icons.chevron_right, onPressed: () => last ? _finish() : setState(() => _i++)),
              ),
              SizedBox(height: 48, child: last ? null : LinkButton('Lewati', onPressed: _finish)),
            ]);
            if (wide) {
              // Desktop: the illustration is one panel, the words and the action another; not a stretched phone.
              return ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 1040),
                child: Row(crossAxisAlignment: CrossAxisAlignment.center, children: [
                  Expanded(child: Center(child: ConstrainedBox(constraints: const BoxConstraints(maxWidth: 390), child: _Stage(page: _i)))),
                  const SizedBox(width: 48),
                  SizedBox(
                    width: 440,
                    child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
                      topBar,
                      const SizedBox(height: Tok.s24),
                      text,
                      const SizedBox(height: Tok.s16),
                      actions,
                    ]),
                  ),
                ]),
              );
            }
            return ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: Tok.readWidth),
              child: Column(children: [
                topBar,
                Expanded(child: SingleChildScrollView(child: Column(children: [_Stage(page: _i), const SizedBox(height: Tok.s16), text]))),
                actions,
              ]),
            );
          }))),
        ),
      ),
    );
  }
}

/// Back circle (from page 2 on) + the 6 px progress bar of the Figma onboarding frames.
class _TopBar extends StatelessWidget {
  const _TopBar({required this.page, required this.progress, required this.onBack, this.flush = false});
  final bool flush; // desktop text panel: the bar lines up with the title, no phone gutter
  final int page;
  final double progress;
  final VoidCallback onBack;
  @override
  Widget build(BuildContext context) => Padding(
        padding: flush ? EdgeInsets.zero : const EdgeInsets.fromLTRB(Tok.s12, 8, Tok.s20, 0),
        child: Row(children: [
          if (page > 0)
            IconButton(
              tooltip: 'Kembali',
              icon: const Icon(Icons.arrow_back_ios_new, size: 18),
              onPressed: onBack,
              style: ButtonStyle(
                  minimumSize: const WidgetStatePropertyAll(Size(48, 48)),
                  backgroundColor: WidgetStatePropertyAll(Tok.white.withValues(alpha: .75)),
                  shape: const WidgetStatePropertyAll(CircleBorder(side: BorderSide(color: Tok.white)))),
            )
          else
            SizedBox(width: flush ? 0 : 8, height: 48),
          SizedBox(width: flush && page == 0 ? 0 : 12),
          Expanded(
            child: Semantics(
              label: 'Langkah ${page + 1} dari ${_pages.length}',
              child: ClipRRect(
                borderRadius: BorderRadius.circular(3),
                child: Stack(children: [
                  Container(height: 6, color: const Color(0xFFEFE2CE)),
                  AnimatedFractionallySizedBox(
                    duration: MediaQuery.disableAnimationsOf(context) ? Duration.zero : const Duration(milliseconds: 250),
                    widthFactor: progress,
                    child: Container(height: 6, decoration: BoxDecoration(color: Tok.green, borderRadius: BorderRadius.circular(3))),
                  ),
                ]),
              ),
            ),
          ),
        ]),
      );
}

/// Figma "Panggung" (390 x 489 design box, scaled to the screen width). The cards and numbers are an illustration of
/// the product, labelled as an example, never real data.
class _Stage extends StatelessWidget {
  const _Stage({required this.page});
  final int page;

  static Widget _tile(IconData icon, Color bg, double l, double t) => Positioned(
        left: l,
        top: t,
        child: Container(
          width: 58,
          height: 58,
          decoration: BoxDecoration(color: bg, borderRadius: BorderRadius.circular(18), border: Border.all(color: Tok.white, width: 3)),
          child: Icon(icon, size: 26, color: Tok.brown900),
        ),
      );

  static Widget _sparkle(double size, double l, double t) =>
      Positioned(left: l, top: t, child: Icon(Icons.auto_awesome, size: size, color: const Color(0xFFE8B84B)));

  @override
  Widget build(BuildContext context) {
    final children = switch (page) {
      0 => <Widget>[
          _tile(Icons.bar_chart_rounded, Tok.mint, 40, 40),
          _tile(Icons.chat_bubble_outline, const Color(0xFFF7EBD6), 167, 11),
          _tile(Icons.inventory_2_outlined, Tok.errorBg, 305, 51),
          Positioned(
            left: 92,
            top: 121,
            width: 206,
            height: 78,
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
              decoration: BoxDecoration(color: Tok.white.withValues(alpha: .92), borderRadius: BorderRadius.circular(20), border: Border.all(color: Tok.white)),
              child: Row(children: [
                Expanded(
                  child: Column(mainAxisAlignment: MainAxisAlignment.center, crossAxisAlignment: CrossAxisAlignment.start, children: [
                    Text('Keputusan hari ini', maxLines: 1, overflow: TextOverflow.ellipsis, style: ts(12, FontWeight.w400, Tok.sub)),
                    FittedBox(
                        fit: BoxFit.scaleDown,
                        child: Text.rich(TextSpan(children: [TextSpan(text: '2 ', style: tsDisplay(26, Tok.ink)), TextSpan(text: '/ 3 selesai', style: ts(12, FontWeight.w400, Tok.sub))]))),
                  ]),
                ),
                Container(width: 44, height: 44, decoration: const BoxDecoration(color: Tok.green, shape: BoxShape.circle), child: const Icon(Icons.check, color: Tok.white)),
              ]),
            ),
          ),
          const Positioned(left: 85, top: 210, child: Mascot(key: ValueKey('intro-mascot-0'), size: 220, idlePose: 'senang', enter: true)),
        ],
      1 => <Widget>[
          const Positioned(left: 105, top: -26, child: Mascot(key: ValueKey('intro-mascot-1'), size: 200, idlePose: 'kaca_pembesar', enter: true)), // square box: the 4:3 image sits mid-box, lift it so the box edge clears the cards
          Positioned(
            left: 30,
            top: 150,
            width: 330,
            child: Column(children: [
              _feature(Icons.bar_chart_rounded, Tok.mint, 'Riset pasar', .74, Tok.green, '3 pesaing dibandingkan'),
              const SizedBox(height: 10),
              _feature(Icons.person_outline, const Color(0xFFF7EBD6), 'Persona AI', .56, const Color(0xFFC08A5B), '5 calon pembeli'),
              const SizedBox(height: 10),
              _feature(Icons.lightbulb_outline, Tok.errorBg, 'Hipotesis', .32, Tok.error, '1 siap diuji'),
            ]),
          ),
        ],
      _ => <Widget>[
          const Positioned(left: 75, top: 150, child: Mascot(key: ValueKey('intro-mascot-2'), size: 240, idlePose: 'piala', enter: true)),
          Positioned(
            left: 101,
            top: 50,
            child: Container(
              height: 46,
              padding: const EdgeInsets.symmetric(horizontal: 16),
              decoration: BoxDecoration(color: Tok.greenText, borderRadius: BorderRadius.circular(22), border: Border.all(color: Tok.white, width: 3)),
              child: Row(mainAxisSize: MainAxisSize.min, children: [
                const Icon(Icons.star_rounded, size: 18, color: Tok.white),
                const SizedBox(width: 8),
                Text('Selangkah lebih yakin', style: ts(12, FontWeight.w600, Tok.white)),
              ]),
            ),
          ),
          _sparkle(26, 40, 90),
          _sparkle(20, 330, 60),
          _sparkle(16, 335, 260),
          _sparkle(14, 30, 320),
        ],
    };
    return LayoutBuilder(builder: (context, c) {
      final w = c.maxWidth.clamp(0.0, 390.0);
      return Semantics(
        container: true,
        label: 'Ilustrasi contoh tampilan SIDEKICK',
        child: ExcludeSemantics(
          child: SizedBox(
            width: w,
            height: 489 * w / 390,
            child: FittedBox(
              child: SizedBox(width: 390, height: 489, child: Stack(clipBehavior: Clip.none, children: [
                ...children,
                Positioned(left: 0, right: 0, bottom: 0, child: Center(child: Text('Contoh tampilan', style: ts(11, FontWeight.w500, Tok.sub)))),
              ])),
            ),
          ),
        ),
      );
    });
  }

  static Widget _feature(IconData icon, Color tint, String title, double v, Color bar, String caption) => Container(
        height: 82,
        padding: const EdgeInsets.fromLTRB(12, 12, 14, 12),
        decoration: BoxDecoration(color: Tok.white.withValues(alpha: .95), borderRadius: BorderRadius.circular(20), border: Border.all(color: Tok.white)),
        child: Row(children: [
          Container(width: 44, height: 44, decoration: BoxDecoration(color: tint, borderRadius: BorderRadius.circular(14)), child: Icon(icon, size: 22, color: Tok.brown900)),
          const SizedBox(width: 12),
          Expanded(
            child: Column(mainAxisAlignment: MainAxisAlignment.center, crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(title, style: ts(14, FontWeight.w600)),
              const SizedBox(height: 4),
              ClipRRect(
                borderRadius: BorderRadius.circular(3),
                child: Stack(children: [
                  Container(height: 6, color: const Color(0xFFEFE2CE)),
                  FractionallySizedBox(widthFactor: v, child: Container(height: 6, color: bar)),
                ]),
              ),
              const SizedBox(height: 4),
              Text(caption, style: ts(12, FontWeight.w400, Tok.sub)),
            ]),
          ),
          const Icon(Icons.chevron_right, size: 16, color: Tok.sub),
        ]),
      );
}
