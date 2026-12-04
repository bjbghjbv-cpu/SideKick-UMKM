import 'package:material_ui/material_ui.dart';

import '../core/app_state.dart';
import '../core/daily.dart';
import '../core/nav.dart';
import '../core/theme.dart';
import '../ui/evidence.dart';
import '../ui/labels.dart';
import '../ui/mascot.dart';
import '../ui/widgets.dart';
import 'connect.dart';
import 'readiness.dart';
import 'reviews.dart';

const _tabOf = {'ulasan': 0, 'penjualan': 1, 'simulasi': 2};
const _targetLabel = {'ulasan': 'Buka Ulasan', 'penjualan': 'Buka Prediksi', 'simulasi': 'Buka Simulasi', 'rekomendasi': 'Buka Rekomendasi'};
const _prefer = ['ulasan', 'reaksi', 'rencana', 'skenario', 'prakiraan', 'hitungan'];

/// Opens the product and the screen an action belongs to. The ids come from the server, so after a fresh sign-in the
/// same action still lands on the right product.
Future<void> openDailyAction(AppState app, DailyAction a) async {
  app.selectProduct(a.productId);
  final nav = rootNavigatorKey.currentState;
  if (nav == null) return;
  await nav.push(MaterialPageRoute<void>(
      builder: (_) => a.target == 'rekomendasi' ? ReadinessScreen(productId: a.productId) : PostReleaseScreen(productId: a.productId, initialTab: _tabOf[a.target] ?? 0)));
}

/// Static Kiki pose for the Ringkasan Harian header: waiting = magnifier, failed = sad, no action = confused,
/// actions present = pointing at them, otherwise the happy default.
String dailyPose({required bool loaded, required bool loading, required bool failed, required int actions}) {
  if (failed) return 'sedih';
  if (!loaded) return loading ? 'kaca_pembesar' : 'senang';
  return actions == 0 ? 'bingung' : 'menunjuk';
}

String _hello(String? name) {
  final h = DateTime.now().hour;
  final w = h < 11 ? 'pagi' : h < 15 ? 'siang' : h < 19 ? 'sore' : 'malam';
  final n = (name ?? '').trim().split(RegExp(r'\s+')).first;
  return 'Selamat $w${n.isEmpty ? '' : ', $n'}!';
}

/// 03.1 Ringkasan Harian card: up to three numbered actions from stored, reviewed results.
class DailySummaryCard extends StatefulWidget {
  const DailySummaryCard({super.key});
  @override
  State<DailySummaryCard> createState() => _DailySummaryCardState();
}

class _DailySummaryCardState extends State<DailySummaryCard> {
  DailyCtl? _ctl;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AppScope.read(context);
    final c = dailyCtl(app);
    if (c != _ctl) {
      _ctl?.removeListener(_rebuild);
      _ctl = c..addListener(_rebuild);
      if (app.business?.isPro ?? false) WidgetsBinding.instance.addPostFrameCallback((_) => c.load());
    }
  }

  void _rebuild() {
    if (mounted) setState(() {});
  }

  @override
  void dispose() {
    _ctl?.removeListener(_rebuild);
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final app = AppScope.of(context);
    final c = _ctl!;
    final n = c.actions.length;
    if (!(app.business?.isPro ?? false)) {
      return SoftCard(
        tint: true,
        padding: const EdgeInsets.all(Tok.s16),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            Mascot(size: 64, greet: true, state: MascotState.idle),
            const SizedBox(width: Tok.s12),
            Expanded(
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(_hello(app.ownerName), style: ts(13, FontWeight.w400, Tok.sub)),
                Semantics(header: true, child: Text('Ringkasan Harian', style: ts(17, FontWeight.w700))),
              ]),
            ),
          ]),
          const SizedBox(height: Tok.s12),
          const ProLock(feature: 'Ringkasan Harian', stays: 'Produkmu, hasil analisis persona, ulasan, dan penjualan yang sudah ada tetap bisa dibuka dari daftar produk.'),
        ]),
      );
    }
    return SoftCard(
      tint: true,
      padding: const EdgeInsets.all(Tok.s16),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(children: [
          Mascot(size: 64, greet: true, state: c.loading && !c.loaded ? MascotState.thinking : MascotState.idle, idlePose: dailyPose(loaded: c.loaded, loading: c.loading, failed: c.failed, actions: n)),
          const SizedBox(width: Tok.s12),
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(_hello(app.ownerName), style: ts(13, FontWeight.w400, Tok.sub)),
              Semantics(
                header: true,
                child: Text(!c.loaded ? 'Ringkasan Harian' : n == 0 ? 'Belum ada tindakan utama hari ini' : 'Ringkasan Harian: $n tindakan utama', style: ts(17, FontWeight.w700)),
              ),
            ]),
          ),
        ]),
        const SizedBox(height: Tok.s12),
        if (!c.loaded && c.loading) Row(children: [const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2.5, color: Tok.green)), const SizedBox(width: 10), Text('Menyusun ringkasan dari hasil tersimpan...', style: ts(13, FontWeight.w400, Tok.sub))]),
        if (c.failed) Notice('Ringkasan Harian belum dapat dimuat. Periksa koneksi ke server.', action: c.load, actionLabel: 'Muat ulang'),
        if (c.loaded && n == 0) _Empty(next: c.next),
        if (c.decideError != null) ...[Notice(c.decideError!), const SizedBox(height: Tok.s8)],
        for (var i = 0; i < n; i++) Padding(padding: const EdgeInsets.only(bottom: 10), child: _ActionTile(index: i + 1, action: c.actions[i], ctl: c)),
        if (c.loaded && n > 0) Text('Keputusan akhir tetap di tanganmu. Tindakan ini hanya dirangkum dari hasil yang sudah tersimpan dan ditinjau.', style: ts(12, FontWeight.w400, Tok.sub)),
      ]),
    );
  }
}

class _Empty extends StatelessWidget {
  const _Empty({required this.next});
  final Map<String, dynamic>? next;
  @override
  Widget build(BuildContext context) {
    final app = AppScope.read(context);
    final p = app.activeProduct;
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Text('${next?['text'] ?? 'Impor ulasan atau data penjualan, atau jalankan analisis persona.'}', style: ts(14, FontWeight.w400)),
      if (p != null) ...[
        const SizedBox(height: Tok.s12),
        SecondaryButton('Hubungkan data', onPressed: () => Navigator.of(context).push(MaterialPageRoute<void>(builder: (_) => ConnectDataScreen(productId: p.id)))),
      ],
    ]);
  }
}

class _ActionTile extends StatefulWidget {
  const _ActionTile({required this.index, required this.action, required this.ctl});
  final int index;
  final DailyAction action;
  final DailyCtl ctl;
  @override
  State<_ActionTile> createState() => _ActionTileState();
}

class _ActionTileState extends State<_ActionTile> {
  bool _changing = false;

  Future<void> _decide(String decision, String verb) async {
    final note = await showDialog<String>(context: context, builder: (c) => _NoteDialog(verb: verb, title: widget.action.title));
    if (note == null || !mounted) return; // null = cancelled
    final saved = await widget.ctl.decide(widget.action, decision, note);
    if (saved && mounted) setState(() => _changing = false);
  }

  @override
  Widget build(BuildContext context) {
    final a = widget.action;
    final d = a.decision;
    final busy = widget.ctl.decidingId == a.id;
    final refs = a.refs.toList()..sort((x, y) => _rank(x['type']).compareTo(_rank(y['type'])));
    return SoftCard(
      padding: const EdgeInsets.all(12),
      child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Container(width: 28, height: 28, alignment: Alignment.center, decoration: const BoxDecoration(color: Tok.brown900, shape: BoxShape.circle), child: Text('${widget.index}', style: ts(13, FontWeight.w700, Tok.white))),
        const SizedBox(width: 10),
        Expanded(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(a.title, style: ts(14, FontWeight.w600)),
            const SizedBox(height: 2),
            Text(a.reason, style: ts(13, FontWeight.w400, Tok.sub)),
            const SizedBox(height: 6),
            Wrap(spacing: 6, runSpacing: 4, crossAxisAlignment: WrapCrossAlignment.center, children: [
              for (final o in a.origins) OriginLabel(o),
              Pill(a.reviewStatus),
            ]),
            const SizedBox(height: 4),
            Text('${a.productName} · versi ${a.versionNo}', style: ts(12, FontWeight.w400, Tok.sub)),
            const SizedBox(height: 4),
            OutlinedButton(style: buttonStyle(filled: false), onPressed: () async {
              await openDailyAction(AppScope.read(context), a);
              if (mounted) widget.ctl.load();
            }, child: Text(_targetLabel[a.target] ?? 'Buka')),
            // own row on every card, so "Lihat bukti" never jumps between layouts
            if (refs.isNotEmpty) EvidenceLink(evidenceId: 'ref:${refs[0]['type']}:${refs[0]['id']}', label: 'Lihat bukti'),
            const SizedBox(height: 4),
            if (d != null && !_changing) ...[
              Wrap(spacing: 8, crossAxisAlignment: WrapCrossAlignment.center, children: [
                Pill(d.label, dark: true),
                LinkButton('Ubah keputusan', onPressed: () => setState(() => _changing = true), align: Alignment.centerLeft),
              ]),
              if ((d.note ?? '').isNotEmpty) Text(d.note!, style: ts(12, FontWeight.w400, Tok.sub)),
            ] else if (busy)
              const SizedBox(width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2))
            else
              Row(children: [
                for (final (k, label, verb) in const [('diterima', 'Terima', 'Terima'), ('ditunda', 'Tunda', 'Tunda'), ('ditolak', 'Tolak', 'Tolak')]) ...[
                  Expanded(
                    child: OutlinedButton(
                      style: buttonStyle(filled: false).copyWith(padding: const WidgetStatePropertyAll(EdgeInsets.symmetric(horizontal: 4)), minimumSize: const WidgetStatePropertyAll(Size(0, 48))),
                      onPressed: () => _decide(k, verb),
                      child: Text(label),
                    ),
                  ),
                  if (k != 'ditolak') const SizedBox(width: 8),
                ],
              ]),
          ]),
        ),
      ]),
    );
  }

  static int _rank(Object? t) {
    final i = _prefer.indexOf('$t');
    return i < 0 ? 99 : i;
  }

}

/// Optional note before a decision is saved. Owns its controller so closing the dialog never touches a disposed one.
class _NoteDialog extends StatefulWidget {
  const _NoteDialog({required this.verb, required this.title});
  final String verb, title;
  @override
  State<_NoteDialog> createState() => _NoteDialogState();
}

class _NoteDialogState extends State<_NoteDialog> {
  final _note = TextEditingController();
  @override
  void dispose() {
    _note.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
        backgroundColor: Tok.white,
        title: Text('${widget.verb} tindakan ini?', style: ts(17, FontWeight.w700)),
        content: SingleChildScrollView(
          child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(widget.title, style: ts(13, FontWeight.w600)),
            const SizedBox(height: Tok.s12),
            TextField(key: const Key('decision-note'), controller: _note, maxLength: 500, maxLines: 3, minLines: 1, decoration: const InputDecoration(labelText: 'Catatan (opsional)')),
          ]),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.of(context).pop(), child: const Text('Batal')),
          FilledButton(onPressed: () => Navigator.of(context).pop(_note.text), child: const Text('Simpan keputusan')),
        ],
      );
}
