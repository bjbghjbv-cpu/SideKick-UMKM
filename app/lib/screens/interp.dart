import 'package:material_ui/material_ui.dart';

import '../core/analysis.dart' show Json;
import '../core/app_state.dart';
import '../core/ops.dart';
import '../core/theme.dart';
import '../ui/widgets.dart';

/// Reporting + Critic interpretation of one stored plan or scenario (T6a-4). Shows the status the API gives,
/// honestly: diterbitkan / ditahan / perlu_data / gagal, and "usang" when the subject was recalculated.
class InterpCard extends StatelessWidget {
  const InterpCard({super.key, required this.ctl, required this.kind, required this.id, required this.label, this.onConsult});
  final OpsCtl ctl;
  final String kind, id, label; // kind: skenario | rencana
  final VoidCallback? onConsult;

  @override
  Widget build(BuildContext context) {
    final k = OpsCtl.key(kind, id);
    final j = ctl.interps[k];
    final busy = ctl.interpBusy.contains(k);
    final err = ctl.interpError[k];
    final status = j?['status'] as String?;
    final recs = [for (final r in (j?['recommendations'] as List? ?? const [])) r as Json];
    Json? pub;
    for (final r in recs) {
      if (r['stage'] == 'diterbitkan') pub = r;
    }
    final shown = pub ?? ((j?['latest_published'] as Json?)?['recommendations'] as List?)?.cast<Json>().where((r) => r['stage'] == 'diterbitkan').firstOrNull;
    final reviews = [for (final r in (j?['reviews'] as List? ?? const [])) r as Json];
    final stale = j?['stale'] == true;
    final pro = AppScope.of(context).business?.isPro ?? false;
    if (!pro && j == null) {
      return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        const ProLock(feature: 'Tafsiran Reporting dan Critic', stays: 'Angka hasil hitungan tetap tampil, dan Konsultasi Bisnis tetap bisa dipakai dalam batas harian.'),
        if (onConsult != null) ...[const SizedBox(height: 8), SizedBox(height: 48, child: OutlinedButton(onPressed: onConsult, child: const Text('Konsultasikan')))],
      ]);
    }
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Wrap(spacing: 8, runSpacing: 4, crossAxisAlignment: WrapCrossAlignment.center, children: [
        SizedBox(
          height: 48,
          child: OutlinedButton(onPressed: busy ? null : () => ctl.interpret(kind, id), child: Text(busy ? 'Memeriksa...' : label)),
        ),
        if (onConsult != null) SizedBox(height: 48, child: OutlinedButton(onPressed: onConsult, child: const Text('Konsultasikan'))),
      ]),
      if (err != null) ...[const SizedBox(height: 8), Notice(err)],
      if (busy) Padding(padding: const EdgeInsets.only(top: 8), child: Text('Reporting Agent menyusun, Critic Agent memeriksa angka tersimpan.', style: ts(12, FontWeight.w400, Tok.sub))),
      if (j != null && !busy) ...[
        const SizedBox(height: 8),
        if (stale) ...[
          const Notice('Tafsiran usang: hasil ini sudah digantikan (dihitung ulang atau data berubah). Teks lama tetap terbaca, tetapi bukan tafsiran angka terbaru.', error: false),
          const SizedBox(height: 8),
        ],
        Wrap(spacing: 8, runSpacing: 4, children: [
          Pill(switch (status) {
            'diterbitkan' => 'Diterbitkan setelah diperiksa Critic',
            'ditahan' => 'Ditahan oleh Critic',
            'perlu_data' => 'Perlu data',
            'gagal' => 'Tafsiran gagal',
            'berjalan' => 'Sedang diperiksa',
            _ => '$status',
          }, dark: status == 'diterbitkan' && !stale),
          if (stale) const Pill('Usang'),
        ]),
        if (status == 'perlu_data' && j['data_question'] != null) _line('${j['data_question']}'),
        if ((status == 'ditahan' || status == 'gagal') && j['hold_reason'] != null) _line('${j['hold_reason']}'),
        if (shown != null) ...[
          const SizedBox(height: 8),
          Text('${shown['summary']}', style: ts(14, FontWeight.w500)),
          for (final c in (shown['claims'] as List? ?? const []))
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Text('•  ${(c as Json)['correction'] ?? c['text']}${c['lowered'] == true ? ' (keyakinan diturunkan)' : ''}', style: ts(13, FontWeight.w400)),
            ),
        ],
        if (reviews.isNotEmpty)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Text(
                'Critic Agent: ${reviews.last['verdict'] ?? reviews.last['status']}${((reviews.last['reasons'] as List?)?.isNotEmpty ?? false) ? ' (${(reviews.last['reasons'] as List).join('; ')})' : ''}',
                style: ts(12, FontWeight.w500, Tok.sub)),
          ),
      ],
    ]);
  }

  Widget _line(String t) => Padding(padding: const EdgeInsets.only(top: 6), child: Text(t, style: ts(13, FontWeight.w400)));
}
