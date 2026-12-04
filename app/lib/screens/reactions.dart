import 'package:material_ui/material_ui.dart';

import '../core/analysis.dart';
import '../core/theme.dart';
import '../ui/evidence.dart';
import '../ui/labels.dart';
import '../ui/mascot.dart';
import '../ui/widgets.dart';
import 'analysis.dart';
import 'chat.dart';
import 'readiness.dart';

/// 02.3 Tanggapan Persona (F04).
class ReactionsScreen extends StatelessWidget {
  const ReactionsScreen({super.key, this.productId});
  final String? productId;
  @override
  Widget build(BuildContext context) => ScreenFrame(
        title: 'Tanggapan Persona',
        subtitle: 'Langkah 3 dari 4 · Customer Simulation Agent',
        maxWidth: 1040,
        child: ReactionsBody(productId: productId),
      );
}

class ReactionsBody extends StatelessWidget {
  const ReactionsBody({super.key, this.productId});
  final String? productId;
  @override
  Widget build(BuildContext context) => AnalysisHost(
        productId: productId,
        empty: const NoProduct(what: 'Tanggapan persona butuh produk.'),
        builder: (c, p, ctl) => _View(productId: p.id, ctl: ctl),
      );
}

class _View extends StatelessWidget {
  const _View({required this.productId, required this.ctl});
  final String productId;
  final AnalysisCtl ctl;

  @override
  Widget build(BuildContext context) {
    final r = ctl.reacts;
    final children = <Widget>[];
    if (ctl.loadError != null) children.addAll([Notice(ctl.loadError!, action: ctl.load, actionLabel: 'Muat ulang'), const SizedBox(height: Tok.s12)]);
    if (ctl.actionError != null) children.addAll([Notice(ctl.actionError!), const SizedBox(height: Tok.s12)]);
    if (ctl.needsRetest && !ctl.running) children.addAll([RetestBanner(ctl: ctl), const SizedBox(height: Tok.s12)]);
    if (!ctl.loaded && ctl.loadError == null) {
      children.add(const Center(child: Padding(padding: EdgeInsets.all(24), child: CircularProgressIndicator())));
    } else if (ctl.run == null) {
      children.addAll([
        const KikiNote(state: MascotState.needsEvidence, pose: 'bingung', text: 'Belum ada tanggapan persona untuk versi ini. Jalankan analisis di langkah 2 dulu.'),
        const SizedBox(height: Tok.s12),
        SecondaryButton('Ke perbandingan pesaing', onPressed: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => CompetitorScreen(productId: productId)))),
      ]);
    } else if (ctl.running) {
      children.add(const KikiNote(state: MascotState.thinking, pose: 'duduk', text: 'Analisis masih berjalan; tanggapan persona muncul setelah selesai.'));
    } else if (r != null) {
      children.addAll(_summary(r));
      children.add(const SizedBox(height: Tok.s16));
      children.add(TwoUp(children: [for (final p in ctl.personas) _PersonaCard(p: p, productId: productId, ctl: ctl)]));
    }
    children.addAll([
      const SizedBox(height: Tok.s12),
      ActionWidth(child: Column(children: [
      PrimaryButton('Lihat Rekomendasi Kesiapan',
          onPressed: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => ReadinessScreen(productId: productId)))),
      const SizedBox(height: Tok.s8),
      SecondaryButton('Chat dengan persona', onPressed: ctl.personas.isEmpty ? null : () => _chat(context, ctl.personas.first['persona_id'] as String)),
      ])),
    ]);
    // short lists: build everything so keyboard Tab reaches the primary action below the fold
    return ListView(scrollCacheExtent: const ScrollCacheExtent.pixels(6000), padding: const EdgeInsets.fromLTRB(Tok.s20, Tok.s16, Tok.s20, Tok.s24), children: children);
  }

  void _chat(BuildContext context, String personaId) =>
      Navigator.of(context).push(MaterialPageRoute(builder: (_) => ChatScreen(productId: productId, personaId: personaId)));

  List<Widget> _summary(Map r) {
    final c = r['counts'] as Map;
    final t = (c['Tertarik'] as num).toInt(), g = (c['Ragu'] as num).toInt(), m = (c['Menolak'] as num).toInt();
    final fail = (c['gagal'] as num).toInt(), wait = (c['menunggu'] as num).toInt();
    final done = t + g + m;
    return [
      SoftCard(
        tint: true,
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            Expanded(child: Semantics(header: true, child: Text('$done persona menanggapi', key: const Key('summary-done'), style: ts(16, FontWeight.w700)))),
            Wrap(spacing: 4, children: [for (final o in (r['origins'] as List)) OriginLabel(o as String)]),
          ]),
          const SizedBox(height: 10),
          if (done > 0)
            Semantics(
              label: '$t tertarik, $g ragu, $m menolak',
              excludeSemantics: true,
              child: ClipRRect(
                borderRadius: BorderRadius.circular(4),
                child: SizedBox(height: 10, child: Row(children: [
                  if (t > 0) Expanded(flex: t, child: Container(color: Tok.green)),
                  if (g > 0) Expanded(flex: g, child: Container(color: Tok.mintStroke)),
                  if (m > 0) Expanded(flex: m, child: Container(color: Tok.warnText)),
                ])),
              ),
            ),
          const SizedBox(height: 6),
          Text('$t Tertarik · $g Ragu · $m Menolak', key: const Key('summary-counts'), style: ts(13, FontWeight.w600)),
          if (fail > 0) Text('$fail persona gagal ditanggapi; coba lagi per persona di bawah.', style: ts(13, FontWeight.w500, Tok.error)),
          if (wait > 0) Text('$wait persona belum ditanggapi.', style: ts(13, FontWeight.w400, Tok.sub)),
        ]),
      ),
    ];
  }
}

class _PersonaCard extends StatelessWidget {
  const _PersonaCard({required this.p, required this.productId, required this.ctl});
  final Json p;
  final String productId;
  final AnalysisCtl ctl;
  @override
  Widget build(BuildContext context) {
    final prof = (p['profile'] as Map?) ?? const {};
    final label = '${prof['label'] ?? 'Persona'}';
    final state = p['state'] as String;
    final att = p['attitude'] as String?;
    final sub = [if (prof['occupation'] != null) '${prof['occupation']}', if (prof['age'] != null) '${prof['age']} th'].join(' · ');
    final ev = [for (final e in (p['evidence_ids'] as List)) '$e'];
    return SoftCard(
      key: ValueKey('persona-${p['persona_id']}'),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(children: [
          CircleAvatar(radius: 18, backgroundColor: Tok.mint, child: Text(label.isEmpty ? '?' : label[0].toUpperCase(), style: ts(14, FontWeight.w700))),
          const SizedBox(width: 10),
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(label, style: ts(14, FontWeight.w700)),
              if (sub.isNotEmpty) Text(sub, style: ts(12, FontWeight.w400, Tok.sub)),
            ]),
          ),
          if (state == 'selesai') AttitudeChip(att!),
        ]),
        if (prof['budget'] != null || prof['needs'] != null) ...[
          const SizedBox(height: 6),
          if (prof['budget'] != null) Text('Anggaran: ${prof['budget']}', style: ts(12, FontWeight.w400, Tok.sub)),
          if (prof['needs'] != null) Text('Kebutuhan: ${prof['needs']}', style: ts(12, FontWeight.w400, Tok.sub)),
        ],
        const SizedBox(height: 8),
        if (state == 'selesai') ...[
          Text('${p['reason']}', style: ts(14, FontWeight.w400)),
          if (p['quote'] != null) Padding(padding: const EdgeInsets.only(top: 6), child: Text('"${p['quote']}"', style: ts(13, FontWeight.w400, Tok.sub).copyWith(fontStyle: FontStyle.italic))),
          if (p['assumption'] != null) Padding(padding: const EdgeInsets.only(top: 6), child: Text('Asumsi: ${p['assumption']}', style: ts(13, FontWeight.w400, Tok.sub))),
          const SizedBox(height: 8),
          Wrap(spacing: 8, runSpacing: 4, crossAxisAlignment: WrapCrossAlignment.center, children: [
            OriginLabel(p['origin'] as String?),
            for (var i = 0; i < ev.length; i++) EvidenceLink(evidenceId: ev[i], label: 'Bukti ${i + 1}'),
          ]),
          const SizedBox(height: 8),
          SecondaryButton('Wawancarai persona ini',
              onPressed: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => ChatScreen(productId: productId, personaId: '${p['persona_id']}')))),
        ] else if (state == 'gagal') ...[
          Notice('Tanggapan persona ini gagal: ${p['failure_reason'] ?? 'tidak diketahui'}'),
          if (ctl.run?['can_retry'] == true) LinkButton('Coba lagi persona ini', align: Alignment.centerLeft, onPressed: ctl.busy ? null : () => ctl.retry(personaId: '${p['persona_id']}')),
        ] else
          Text('Menunggu tanggapan awal.', style: ts(13, FontWeight.w400, Tok.sub)),
      ]),
    );
  }
}

/// Attitude as text + icon + fill (never colour alone): Tertarik green, Ragu cream, Menolak rose.
class AttitudeChip extends StatelessWidget {
  const AttitudeChip(this.a, {super.key});
  final String a;
  @override
  Widget build(BuildContext context) {
    final (bg, fg, line, icon) = switch (a) {
      'Tertarik' => (Tok.greenBg, Tok.greenText, Tok.mintLine, Icons.thumb_up_alt_outlined),
      'Ragu' => (Tok.surface2, Tok.brown700, Tok.line, Icons.help_outline),
      _ => (Tok.warnBg, const Color(0xFF9E2222), const Color(0xFFF0B3AD), Icons.thumb_down_alt_outlined),
    };
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
      decoration: BoxDecoration(color: bg, borderRadius: BorderRadius.circular(Tok.rPill), border: Border.all(color: line)),
      child: Row(mainAxisSize: MainAxisSize.min, children: [
        Icon(icon, size: 14, color: fg),
        const SizedBox(width: 4),
        Text(a, style: ts(12, FontWeight.w600, fg)),
      ]),
    );
  }
}
