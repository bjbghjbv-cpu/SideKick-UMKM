import 'package:material_ui/material_ui.dart';

import '../core/app_state.dart';
import '../core/theme.dart';
import '../ui/mascot.dart';
import '../ui/widgets.dart';
import 'profile.dart';

/// 01.6 Pilih jalur (Figma "Pilih Jalur"). Nothing is preselected (kept from S2): the owner picks a card, then "Lanjutkan".
class StageScreen extends StatefulWidget {
  const StageScreen({super.key});
  @override
  State<StageScreen> createState() => _StageScreenState();
}

class _StageScreenState extends State<StageScreen> {
  String? _stage;

  @override
  Widget build(BuildContext context) {
    final app = AppScope.of(context);
    final first = (app.ownerName ?? '').trim().split(RegExp(r'\s+')).first;
    final full = app.business?.quotaFull ?? false;
    void go() => Navigator.of(context).push(MaterialPageRoute(builder: (_) => ProfileScreen(stage: _stage!)));
    final wide = MediaQuery.sizeOf(context).width >= Tok.phoneBreakpoint;
    return ScreenFrame(
      maxWidth: wide ? 880 : Tok.readWidth,
      title: app.business?.name ?? 'Pilih Jalur',
      top: const Color(0xFFCDEFD8),
      child: Column(children: [
        Expanded(
          child: ListView(padding: const EdgeInsets.fromLTRB(Tok.s20, 0, Tok.s20, Tok.s16), children: [
            Row(crossAxisAlignment: CrossAxisAlignment.center, children: [
              const Mascot(size: 112, idlePose: 'gembira', greet: true),
              const SizedBox(width: 10),
              Expanded(
                child: Container(
                  padding: const EdgeInsets.all(14),
                  decoration: BoxDecoration(color: Tok.white, borderRadius: BorderRadius.circular(Tok.rBubble)),
                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    Text(first.isEmpty ? 'Hai!' : 'Hai, $first!', style: ts(17, FontWeight.w600)),
                    const SizedBox(height: 2),
                    Text('Produkmu sedang di tahap mana?', style: ts(15, FontWeight.w400, Tok.sub)),
                  ]),
                ),
              ),
            ]),
            const SizedBox(height: Tok.s16),
            Semantics(header: true, child: Text('Pilih jalurmu', style: ts(28, FontWeight.w700))),
            const SizedBox(height: 4),
            Text('Pilih jalur yang sesuai. Kamu bisa menambah produk lain kapan saja dari Beranda.', style: ts(15, FontWeight.w400, Tok.sub)),
            const SizedBox(height: Tok.s16),
            if (full) ...[
              Notice('Paket Gratis dibatasi ${app.business!.productLimit} produk. Tingkatkan paket untuk menambah produk.'),
              const SizedBox(height: Tok.s12),
            ],
            if (wide)
              Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Expanded(child: _OptionCard(
                  icon: Icons.lightbulb_outline,
                  title: 'Saya punya ide produk',
                  subtitle: 'Uji sebelum diluncurkan',
                  body: 'Uji ide sebelum diluncurkan: bandingkan pesaing, dengarkan persona, dan susun hipotesis.',
                  tags: const ['Riset pasar', 'Persona AI', 'Hipotesis'],
                  tint: Tok.mint,
                  selected: _stage == stageIdea,
                  onTap: full ? null : () => setState(() => _stage = stageIdea))),
                const SizedBox(width: 14),
                Expanded(child: _OptionCard(
                  icon: Icons.bar_chart_rounded,
                  title: 'Produk saya sudah dijual',
                  subtitle: 'Analisis setelah peluncuran',
                  body: 'Langsung analisis ulasan, penjualan, dan stok untuk menentukan langkah berikutnya.',
                  tags: const ['Ulasan', 'Penjualan', 'Stok'],
                  tint: Tok.surface2,
                  selected: _stage == stageSold,
                  onTap: full ? null : () => setState(() => _stage = stageSold))),
              ])
            else ...[
              _OptionCard(
                  icon: Icons.lightbulb_outline,
                  title: 'Saya punya ide produk',
                  subtitle: 'Uji sebelum diluncurkan',
                  body: 'Uji ide sebelum diluncurkan: bandingkan pesaing, dengarkan persona, dan susun hipotesis.',
                  tags: const ['Riset pasar', 'Persona AI', 'Hipotesis'],
                  tint: Tok.mint,
                  selected: _stage == stageIdea,
                  onTap: full ? null : () => setState(() => _stage = stageIdea)),
              const SizedBox(height: 14),
              _OptionCard(
                  icon: Icons.bar_chart_rounded,
                  title: 'Produk saya sudah dijual',
                  subtitle: 'Analisis setelah peluncuran',
                  body: 'Langsung analisis ulasan, penjualan, dan stok untuk menentukan langkah berikutnya.',
                  tags: const ['Ulasan', 'Penjualan', 'Stok'],
                  tint: Tok.surface2,
                  selected: _stage == stageSold,
                  onTap: full ? null : () => setState(() => _stage = stageSold)),
            ],
          ]),
        ),
        Padding(
          padding: const EdgeInsets.fromLTRB(Tok.s20, 4, Tok.s20, Tok.s16),
          child: PrimaryButton('Lanjutkan', trailing: Icons.chevron_right, onPressed: _stage == null || full ? null : go),
        ),
      ]),
    );
  }
}

class _OptionCard extends StatelessWidget {
  const _OptionCard({required this.icon, required this.title, required this.subtitle, required this.body, required this.tags, required this.tint, required this.selected, required this.onTap});
  final IconData icon;
  final String title, subtitle, body;
  final List<String> tags;
  final Color tint;
  final bool selected;
  final VoidCallback? onTap;
  @override
  Widget build(BuildContext context) => Semantics(
        button: true,
        selected: selected,
        inMutuallyExclusiveGroup: true,
        enabled: onTap != null,
        child: Material(
          color: Tok.white,
          shape: RoundedRectangleBorder(
              borderRadius: BorderRadius.circular(Tok.rCard), side: BorderSide(color: selected ? Tok.green : Tok.divider, width: selected ? 2 : 1)),
          child: InkWell(
            borderRadius: BorderRadius.circular(Tok.rCard),
            onTap: onTap,
            focusColor: Tok.focus.withValues(alpha: .15),
            child: Padding(
              padding: const EdgeInsets.all(18),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Row(children: [
                  Container(width: 48, height: 48, decoration: BoxDecoration(color: tint, borderRadius: BorderRadius.circular(14)), child: Icon(icon, size: 26, color: Tok.brown900)),
                  const SizedBox(width: 12),
                  Expanded(
                    child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                      Text(title, style: ts(17, FontWeight.w600)),
                      Text(subtitle, style: ts(13, FontWeight.w400, Tok.sub)),
                    ]),
                  ),
                  ExcludeSemantics(
                    child: Container(
                      width: 24,
                      height: 24,
                      decoration: BoxDecoration(shape: BoxShape.circle, color: selected ? Tok.green : Tok.white, border: selected ? null : Border.all(color: Tok.inputLine, width: 1.5)),
                      child: selected ? const Center(child: SizedBox(width: 9, height: 9, child: DecoratedBox(decoration: BoxDecoration(color: Tok.white, shape: BoxShape.circle)))) : null,
                    ),
                  ),
                ]),
                const SizedBox(height: 12),
                Text(body, style: ts(15, FontWeight.w400, Tok.sub)),
                const SizedBox(height: 12),
                Wrap(spacing: 6, runSpacing: 6, children: [
                  for (final t in tags)
                    Container(
                      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                      decoration: BoxDecoration(color: selected ? Tok.mint : Tok.surface2, borderRadius: BorderRadius.circular(Tok.rPill)),
                      child: Text(t, style: ts(12, FontWeight.w600, selected ? Tok.greenText : Tok.brown700)),
                    ),
                ]),
              ]),
            ),
          ),
        ),
      );
}
