import 'package:material_ui/material_ui.dart';

import '../core/app_state.dart';
import '../core/postrelease.dart';
import '../core/theme.dart';
import '../ui/mascot.dart';
import '../ui/widgets.dart';
import 'reviews.dart';

/// 01.8 Semua Siap. Shown once the owner has connected data (01.7 "Analisis Sekarang"); one action: open the analysis.
/// The text names only what was really connected; it never says the analysis is already done.
class ReadyScreen extends StatelessWidget {
  const ReadyScreen({super.key, required this.productId});
  final String productId;

  @override
  Widget build(BuildContext context) {
    final app = AppScope.of(context);
    final ctl = postCtl(app, productId);
    final name = [for (final p in app.products) if (p.id == productId) p.latest.name].firstOrNull ?? 'produkmu';
    final sources = [
      if (ctl.has('transaksi')) 'penjualan',
      if (ctl.has('stok')) 'stok',
      if (ctl.has('ulasan')) 'ulasan',
      if (ctl.has('dataset')) 'dataset',
    ];
    final what = sources.isEmpty ? 'datamu' : sources.join(', ').replaceFirst(RegExp(r', (?=[^,]*$)'), ' dan ');
    return Scaffold(
      backgroundColor: Tok.white,
      body: Backdrop(
        top: const Color(0xFFBFE9CF),
        bottom: const Color(0xFFF6FCF8),
        child: SafeArea(
          child: Center(
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: Tok.readWidth),
              child: Column(children: [
                const SizedBox(height: 24),
                Container(
                  padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
                  decoration: BoxDecoration(color: Tok.white.withValues(alpha: .8), borderRadius: BorderRadius.circular(Tok.rPill), border: Border.all(color: Tok.white)),
                  child: Row(mainAxisSize: MainAxisSize.min, children: [
                    Text('Data terhubung', style: ts(14, FontWeight.w600, Tok.brown900)),
                    const SizedBox(width: 8),
                    Container(width: 9, height: 9, decoration: const BoxDecoration(color: Tok.green, shape: BoxShape.circle)),
                  ]),
                ),
                const SizedBox(height: 14),
                Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 28),
                  child: Column(children: [
                    Semantics(header: true, child: Text('Semua siap!', textAlign: TextAlign.center, style: tsDisplay(40))),
                    const SizedBox(height: Tok.s8),
                    Text('Kiki sudah menerima $what untuk $name${app.business?.name == null ? '' : ' di ${app.business!.name}'}. Buka analisisnya untuk melihat apa yang perlu dilakukan.',
                        textAlign: TextAlign.center, style: ts(16, FontWeight.w400, Tok.sub)),
                  ]),
                ),
                Expanded(
                  child: Center(
                    child: FittedBox(
                      fit: BoxFit.scaleDown,
                      child: SizedBox(
                        width: 340,
                        height: 340,
                        child: Stack(alignment: Alignment.center, children: [
                          Container(
                            width: 340,
                            height: 340,
                            decoration: const BoxDecoration(
                                shape: BoxShape.circle,
                                gradient: RadialGradient(colors: [Color(0x99F4F9B8), Color(0x99CFF2D9), Color(0x00FFFFFF)], stops: [0, .55, 1])),
                          ),
                          const Mascot(size: 270, state: MascotState.success, enter: true, playOnMount: true),
                          for (final (a, s) in const [(Alignment(-.85, -.7), 22.0), (Alignment(.85, -.2), 18.0), (Alignment(.9, .6), 14.0), (Alignment(-.9, .5), 12.0)])
                            Align(alignment: a, child: ExcludeSemantics(child: Icon(Icons.auto_awesome, size: s, color: const Color(0xFFE8B84B)))),
                          Align(alignment: const Alignment(.95, -.95), child: Text('Kiki siap\nmembantu!', textAlign: TextAlign.center, style: ts(13, FontWeight.w600, Tok.greenText))),
                        ]),
                      ),
                    ),
                  ),
                ),
                Padding(
                  padding: const EdgeInsets.fromLTRB(24, 8, 24, 20),
                  child: PrimaryButton('Buka Analisis', trailing: Icons.chevron_right, onPressed: () {
                    Navigator.of(context).pushReplacement(MaterialPageRoute(builder: (_) => PostReleaseScreen(productId: productId)));
                  }),
                ),
              ]),
            ),
          ),
        ),
      ),
    );
  }
}
