import 'package:material_ui/material_ui.dart';

import '../core/analysis.dart' show Json;
import '../core/ops.dart' show fmtQty, rpSigned;
import '../core/postrelease.dart';
import '../core/theme.dart';
import '../ui/widgets.dart';

const _reasons = {
  'hilang': 'Hilang di aplikasi',
  'duplikat_ditolak': 'Duplikat ditolak',
  'beda_nilai': 'Beda nilai',
  'tidak_ada_di_kasir': 'Tidak ada di kasir',
};

String _syncLine(Json s) {
  final st = {'berhasil': 'Berhasil', 'gagal': 'Gagal', 'sebagian': 'Sebagian'}['${s['status']}'] ?? '${s['status']}';
  final n = (s['attempts'] as num?)?.toInt() ?? 1;
  final base = '$st: ${s['accepted']} diterima, ${s['duplicate']} duplikat, ${s['rejected']} ditolak';
  return n > 1 ? '$base (percobaan $n)' : base;
}

/// 01.7 sumber Kasir (full) and 03.3 reconciliation summary (compact). Status text comes from the API; no vendor claim.
class PosCard extends StatelessWidget {
  const PosCard({super.key, required this.ctl, this.compact = false});
  final PostCtl ctl;
  final bool compact;

  Future<void> _connect(BuildContext context) async {
    final csv = TextEditingController(), token = TextEditingController();
    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      showDragHandle: true,
      backgroundColor: Tok.white,
      constraints: const BoxConstraints(maxWidth: 560),
      builder: (c) => Padding(
        padding: EdgeInsets.fromLTRB(Tok.s20, 0, Tok.s20, MediaQuery.viewInsetsOf(c).bottom + Tok.s20),
        child: SingleChildScrollView(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, mainAxisSize: MainAxisSize.min, children: [
            Semantics(header: true, child: Text('Hubungkan ekspor CSV kasir', style: ts(18, FontWeight.w700))),
            const SizedBox(height: 4),
            Text('Ini adapter lokal untuk uji, bukan koneksi ke vendor kasir. Kolom wajib: id_transaksi, tanggal, jumlah (opsional harga_satuan).', style: ts(13, FontWeight.w400, Tok.sub)),
            const SizedBox(height: Tok.s12),
            LabeledField(label: 'Isi CSV kasir', controller: csv, maxLines: 6, keyboard: TextInputType.multiline),
            const SizedBox(height: Tok.s12),
            LabeledField(label: 'Token kasir (opsional)', controller: token, obscure: true, helper: 'Disimpan di server, tidak ditampilkan lagi.'),
            const SizedBox(height: Tok.s16),
            PrimaryButton('Simpan sumber kasir', onPressed: () async {
              final nav = Navigator.of(c);
              await ctl.connectPos(csv.text, token.text);
              if (ctl.posError == null) nav.pop();
            }),
          ]),
        ),
      ),
    );
    csv.dispose();
    token.dispose();
  }

  @override
  Widget build(BuildContext context) => ListenableBuilder(listenable: ctl, builder: (c, _) => _body(c));

  Widget _body(BuildContext context) {
    final connected = ctl.posConnected;
    final last = ctl.pos?['last_sync'] as Json?;
    final recon = ctl.recon;
    final days = [for (final d in (recon?['days'] as List? ?? const [])) d as Json];
    final off = days.where((d) => (d['reasons'] as List).isNotEmpty).toList();
    if (compact && !connected) return const SizedBox.shrink();
    return SoftCard(padding: const EdgeInsets.all(14), child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(children: [
          Expanded(child: Semantics(header: true, child: Text(compact ? 'Rekonsiliasi kasir' : 'Kasir', style: ts(15, FontWeight.w700)))),
          Pill(connected ? 'Terhubung (simulasi)' : 'Belum terhubung', dark: connected),
        ]),
        Text(ctl.posLabel, style: ts(13, FontWeight.w400, Tok.sub)),
        if (last != null) ...[const SizedBox(height: 6), Text(_syncLine(last), style: ts(13, FontWeight.w600)), if (last['error'] != null) Text('${last['error']}', style: ts(12, FontWeight.w400, Tok.sub))],
        if (ctl.posError != null) ...[const SizedBox(height: 8), Notice(ctl.posError!)],
        const SizedBox(height: 8),
        Wrap(spacing: 8, runSpacing: 8, children: [
          if (!connected && !compact)
            OutlinedButton.icon(style: buttonStyle(filled: false), icon: const Icon(Icons.link, size: 18), onPressed: ctl.posBusy ? null : () => _connect(context), label: const Text('Hubungkan ekspor CSV kasir')),
          if (connected) ...[
            if (!compact) OutlinedButton.icon(style: buttonStyle(filled: false), icon: const Icon(Icons.sync, size: 18), onPressed: ctl.posBusy ? null : ctl.syncPos, label: const Text('Sinkronkan')),
            OutlinedButton.icon(style: buttonStyle(filled: false), icon: const Icon(Icons.fact_check_outlined, size: 18), onPressed: ctl.posBusy ? null : ctl.reconcile, label: const Text('Cek rekonsiliasi')),
          ],
        ]),
        if (recon != null) ...[
          const SizedBox(height: 10),
          Semantics(
            liveRegion: true,
            child: Text(recon['matched'] == true ? 'Cocok: total kasir sama dengan data tersimpan' : 'Selisih di ${off.length} hari', style: ts(14, FontWeight.w700)),
          ),
          for (final d in (compact ? off.take(3) : off)) ...[
            const SizedBox(height: 6),
            Text('${d['date']}: kasir ${(d['pos'] as Map)['count']} transaksi (${rpSigned((d['pos'] as Map)['value'])}), tersimpan ${(d['stored'] as Map)['count']} (${rpSigned((d['stored'] as Map)['value'])}); selisih ${fmtQty(d['diff_count'])} transaksi, ${rpSigned(d['diff_value'])}',
                style: ts(13, FontWeight.w500)),
            for (final r in (d['reasons'] as List))
              Text('  ${_reasons['${(r as Map)['reason']}'] ?? r['reason']}: ${r['count']} (${rpSigned(r['value'])})', style: ts(12, FontWeight.w400, Tok.sub)),
          ],
          if ((recon['superseded_days'] as List? ?? const []).isNotEmpty) ...[
            const SizedBox(height: 8),
            Text('Digantikan sumber kasir (tidak ikut dihitung): ${[for (final d in recon['superseded_days'] as List) '${(d as Map)['date']} (${d['rows']} baris CSV/manual)'].join(', ')}. Barisnya tetap tersimpan.',
                style: ts(12, FontWeight.w500, Tok.sub)),
          ],
        ],
      ]),
    );
  }
}
