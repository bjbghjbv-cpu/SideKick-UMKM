import 'package:material_ui/material_ui.dart';

import '../core/analysis.dart';
import '../core/app_state.dart';
import '../core/models.dart';
import '../core/postrelease.dart';
import '../core/theme.dart';
import '../ui/evidence.dart';
import '../ui/labels.dart';
import '../ui/mascot.dart';
import '../ui/widgets.dart';
import 'connect.dart';
import 'data_chat.dart';
import 'sales.dart';
import 'whatif.dart';

/// 03.2 as a pushed screen (from 01.7 "Analisis Sekarang").
class PostReleaseScreen extends StatelessWidget {
  const PostReleaseScreen({super.key, required this.productId, this.initialTab = 0});
  final String productId;
  final int initialTab;
  @override
  Widget build(BuildContext context) => ScreenFrame(title: 'Pasca Rilis', maxWidth: 720, top: Tok.bgGreenTop, child: PostReleaseBody(productId: productId, initialTab: initialTab));
}

final _quick = buttonStyle(filled: false).copyWith(
  minimumSize: const WidgetStatePropertyAll(Size(0, 48)),
  padding: const WidgetStatePropertyAll(EdgeInsets.symmetric(horizontal: 8, vertical: 6)),
  textStyle: WidgetStatePropertyAll(ts(13, FontWeight.w600)),
);

const _tabNames = ['Ulasan', 'Prediksi', 'Simulasi'];

/// 03.2 body: tabs Ulasan | Prediksi | Simulasi. Prediksi (03.3) and Simulasi (03.4) live in sales.dart and whatif.dart.
class PostReleaseBody extends StatefulWidget {
  const PostReleaseBody({super.key, this.productId, this.initialTab = 0});
  final String? productId;
  final int initialTab; // 0 Ulasan, 1 Prediksi, 2 Simulasi (Ringkasan Harian opens the tab its action belongs to)
  @override
  State<PostReleaseBody> createState() => _PostReleaseBodyState();
}

class _PostReleaseBodyState extends State<PostReleaseBody> {
  late int _tab = widget.initialTab.clamp(0, 2);
  PostCtl? _ctl;
  String? _pid;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AppScope.of(context);
    final pid = widget.productId ?? app.activeProduct?.id;
    if (pid != _pid) {
      _ctl?.removeListener(_rebuild);
      _pid = pid;
      _ctl = pid == null ? null : postCtl(app, pid);
      _ctl?.addListener(_rebuild);
      if (_ctl != null) WidgetsBinding.instance.addPostFrameCallback((_) => _ctl?.load());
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
    Product? p;
    for (final x in app.products) {
      if (x.id == _pid) p = x;
    }
    if (p == null) return const NoProduct(what: 'Ulasan dan penjualan terikat pada produk.');
    final ctl = _ctl!;
    return EvidenceScope(
      child: Backdrop(top: Tok.bgGreenTop, bottom: Tok.bgGreenBottom, child: Center(child: ConstrainedBox(constraints: const BoxConstraints(maxWidth: 720), child: ListView(padding: const EdgeInsets.all(Tok.s20), children: [
        Semantics(header: true, child: Text(p.latest.name, style: ts(20, FontWeight.w700))),
        Text(app.business?.name ?? '', style: ts(13, FontWeight.w400, Tok.sub)),
        const SizedBox(height: Tok.s12),
        Semantics(container: true, label: 'Tab Pasca Rilis', child: Segments(labels: _tabNames, index: _tab, onChanged: (i) => setState(() => _tab = i))),
        if (_tab != 1) ...[
          const SizedBox(height: Tok.s12),
          Row(children: [
            Expanded(child: OutlinedButton(style: _quick, onPressed: () => setState(() => _tab = 1), child: const Text('Prediksi Permintaan 7 Hari', textAlign: TextAlign.center))),
            const SizedBox(width: 8),
            Expanded(child: OutlinedButton(style: _quick, onPressed: () => Navigator.of(context).push(MaterialPageRoute<void>(builder: (_) => DataChatScreen(product: p!))), child: const Text('Tanya Data Usaha', textAlign: TextAlign.center))),
          ]),
        ],
        const SizedBox(height: Tok.s16),
        if (_tab == 0) _ReviewsTab(ctl: ctl, product: p) else if (_tab == 1) SalesTab(product: p) else WhatIfTab(product: p),
      ])))),
    );
  }
}

class _ReviewsTab extends StatelessWidget {
  const _ReviewsTab({required this.ctl, required this.product});
  final PostCtl ctl;
  final Product product;

  void _connect(BuildContext c) => Navigator.of(c).push(MaterialPageRoute(builder: (_) => ConnectDataScreen(productId: product.id)));

  @override
  Widget build(BuildContext context) {
    if (!ctl.loaded) {
      return ctl.loadError != null ? StateCard(kind: StateKind.failed, title: 'Ulasan belum dapat dimuat', body: ctl.loadError!, action: ctl.load) : const StateCard(kind: StateKind.loading, title: 'Memuat ulasan...');
    }
    final t = ctl.themes ?? {};
    final pri = ctl.priorities;
    final origins = [for (final o in (t['origins'] as List? ?? const [])) '$o'];
    final analysis = t['analysis'] as Map?;
    final failed = analysis != null && analysis['status'] == 'gagal' && ctl.unanalysed > 0;
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      if (ctl.loadError != null) ...[StateCard(kind: StateKind.failed, title: 'Ulasan belum dapat dimuat', body: ctl.loadError!, action: ctl.load), const SizedBox(height: Tok.s12)],
      if (ctl.release == null) ...[
        Notice('Produk ini belum ditandai sudah dijual.', error: false, action: () => _connect(context), actionLabel: 'Hubungkan data'),
        const SizedBox(height: Tok.s12),
      ],
      if (!ctl.hasReviews) _NoReviews(onConnect: () => _connect(context)) else ...[
        Row(children: [
          Expanded(child: Text('${ctl.reviewTotal} ulasan', style: ts(15, FontWeight.w700))),
          LinkButton('+ Tambah', onPressed: () => _connect(context)),
        ]),
        Text('Sumber: ${ctl.sourceSummary}', style: ts(13, FontWeight.w400)),
        Wrap(spacing: 8, runSpacing: 4, crossAxisAlignment: WrapCrossAlignment.center, children: [
          if (ctl.source('ulasan')?['first'] != null) Text('Periode ${ctl.source('ulasan')!['first']} sampai ${ctl.source('ulasan')!['last']}', style: ts(12, FontWeight.w400, Tok.sub)),
          for (final o in origins) OriginLabel(o),
        ]),
        const SizedBox(height: Tok.s16),
        _AnalysisCard(ctl: ctl, failed: failed, failure: '${analysis?['failure_reason'] ?? ''}'),
        const SizedBox(height: Tok.s16),
        SoftCard(key: const Key('theme-card'), child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Semantics(header: true, child: Text('Tema ulasan', style: ts(16, FontWeight.w700))),
        const SizedBox(height: 4),
        if (pri.isEmpty)
          Text(ctl.unanalysed > 0 ? 'Belum ada tema: ${ctl.unanalysed} ulasan belum dianalisis.' : 'Belum ada tema untuk periode ini.', style: ts(14, FontWeight.w400, Tok.sub))
        else ...[
          Text('${t['unique_total']} ulasan unik dihitung; satu ulasan dihitung sekali per tema.', style: ts(12, FontWeight.w400, Tok.sub)),
          const SizedBox(height: 8),
          for (final x in pri) _ThemeBar(x: x, max: (pri.first['unique_reviews'] as num).toInt(), ctl: ctl),
          if ((t['unanalysed_in_period'] as num? ?? 0) > 0) Text('${t['unanalysed_in_period']} ulasan di periode ini belum dianalisis dan belum masuk hitungan.', style: ts(12, FontWeight.w400, Tok.sub)),
        ],
        ])),
        if (pri.isNotEmpty) ...[
          const SizedBox(height: Tok.s20),
          Semantics(header: true, child: Text('Prioritas perbaikan', style: ts(16, FontWeight.w700))),
          Text('Urut dari jumlah ulasan unik. Biaya diisi sendiri; bila kosong, belum ada perbandingan dampak per biaya.', style: ts(12, FontWeight.w400, Tok.sub)),
          const SizedBox(height: 8),
          for (var i = 0; i < pri.length; i++) _Priority(rank: i + 1, x: pri[i], ctl: ctl),
        ],
        const SizedBox(height: Tok.s20),
        Semantics(header: true, child: Text('Status hipotesis awal', style: ts(16, FontWeight.w700))),
        const SizedBox(height: 4),
        if (ctl.hypotheses.isEmpty)
          Text('Belum ada hipotesis untuk versi ini. Tema ulasan tetap bisa dianalisis tanpa hipotesis.', style: ts(14, FontWeight.w400, Tok.sub))
        else
          for (final h in ctl.hypotheses) _Hypothesis(h: h, ctl: ctl),
      ],
    ]);
  }
}

class _NoReviews extends StatelessWidget {
  const _NoReviews({required this.onConnect});
  final VoidCallback onConnect;
  @override
  Widget build(BuildContext context) => SoftCard(
        tint: true,
        padding: const EdgeInsets.all(Tok.s16),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            const Mascot(size: 72, idlePose: 'bingung'),
            const SizedBox(width: 10),
            Expanded(child: Semantics(header: true, child: Text('Belum ada ulasan', style: ts(15, FontWeight.w700)))),
          ]),
          const SizedBox(height: 8),
          Text('Tambahkan ulasan lewat Hubungkan Data: pilih "Unggah CSV" untuk ulasan dari marketplace atau WhatsApp, atau "Tambah ulasan" untuk menulis satu per satu.', style: ts(14, FontWeight.w400)),
          const SizedBox(height: Tok.s12),
          PrimaryButton('Tambah ulasan', onPressed: onConnect),
        ]),
      );
}

class _AnalysisCard extends StatelessWidget {
  const _AnalysisCard({required this.ctl, required this.failed, required this.failure});
  final PostCtl ctl;
  final bool failed;
  final String failure;
  @override
  Widget build(BuildContext context) {
    final n = ctl.unanalysed;
    if (n == 0 && !ctl.analyzing && ctl.analyzeNote == null && ctl.analyzeError == null && !ctl.providerMissing) return const SizedBox.shrink();
    return SoftCard(padding: const EdgeInsets.all(Tok.s12), child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(children: [
          Mascot(size: 48, state: ctl.analyzing ? MascotState.thinking : (ctl.providerMissing || n > 0 ? MascotState.needsEvidence : MascotState.idle)),
          const SizedBox(width: 10),
          Expanded(
            child: Text(
                ctl.analyzing ? 'Menganalisis ulasan...' : (n > 0 ? '$n ulasan belum dianalisis' : 'Semua ulasan sudah dianalisis'),
                style: ts(14, FontWeight.w600)),
          ),
        ]),
        if (ctl.providerMissing) ...[
          const SizedBox(height: 8),
          const Notice('Layanan analisis belum dikonfigurasi. Ulasanmu tetap tersimpan dan terhitung; tema muncul setelah layanan tersedia.', error: false),
        ],
        if (ctl.analyzeError != null) ...[const SizedBox(height: 8), Notice(ctl.analyzeError!, action: ctl.analyze)],
        if (failed && ctl.analyzeError == null && !ctl.providerMissing) ...[const SizedBox(height: 8), Notice('Analisis terakhir gagal: $failure', action: ctl.analyze)],
        if (ctl.analyzeNote != null) ...[const SizedBox(height: 8), Text(ctl.analyzeNote!, style: ts(13, FontWeight.w400, Tok.sub))],
        if (n > 0 && !(AppScope.of(context).business?.isPro ?? false)) ...[
          const SizedBox(height: 10),
          const ProLock(feature: 'Analisis ulasan', stays: 'Ulasanmu tetap tersimpan, terhitung, dan bisa dibaca; impor tetap terbuka.'),
        ] else if (n > 0) ...[
          const SizedBox(height: 10),
          PrimaryButton('Analisis Ulasan', busy: ctl.analyzing, onPressed: ctl.analyze),
        ],
      ]),
    );
  }
}

/// Bar with the number as text beside it (never colour alone).
class _ThemeBar extends StatelessWidget {
  const _ThemeBar({required this.x, required this.max, required this.ctl});
  final Json x;
  final int max;
  final PostCtl ctl;
  @override
  Widget build(BuildContext context) {
    final n = (x['unique_reviews'] as num).toInt();
    final seen = <String>{};
    final quotes = [for (final q in (x['quotes'] as List)) q as Json].where((q) => seen.add('${q['quote']}')).take(2).toList();
    return Padding(
      padding: const EdgeInsets.only(bottom: Tok.s12),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Semantics(
          label: '${x['theme']}: $n ulasan',
          excludeSemantics: true,
          child: Row(children: [
            SizedBox(width: 96, child: Text('${x['theme']}', style: ts(14, FontWeight.w600), maxLines: 2, overflow: TextOverflow.ellipsis)),
            Expanded(
              child: ClipRRect(
                borderRadius: BorderRadius.circular(4),
                child: LinearProgressIndicator(value: max == 0 ? 0 : n / max, minHeight: 12, color: Tok.greenText, backgroundColor: Tok.surface2),
              ),
            ),
            SizedBox(width: 64, child: Text('$n ulasan', textAlign: TextAlign.right, style: ts(13, FontWeight.w600))),
          ]),
        ),
        for (final q in quotes)
          Padding(
            padding: const EdgeInsets.only(top: 4, left: 8),
            child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Expanded(
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Text('"${q['quote']}"', style: ts(13, FontWeight.w400, Tok.sub)),
                  Wrap(spacing: 8, crossAxisAlignment: WrapCrossAlignment.center, children: [
                    Text('${q['date']} · ${q['role']}', style: ts(12, FontWeight.w400, Tok.sub)),
                    if (ctl.originOf('${q['review_id']}') != null) OriginLabel(ctl.originOf('${q['review_id']}')),
                  ]),
                ]),
              ),
              RefLink(type: 'ulasan', id: '${q['review_id']}', label: 'Buka'),
            ]),
          ),
      ]),
    );
  }
}

class _Priority extends StatefulWidget {
  const _Priority({required this.rank, required this.x, required this.ctl});
  final int rank;
  final Json x;
  final PostCtl ctl;
  @override
  State<_Priority> createState() => _PriorityState();
}

class _PriorityState extends State<_Priority> {
  final _node = FocusNode(debugLabel: 'cost-origin');
  @override
  void dispose() {
    _node.dispose();
    super.dispose();
  }

  Future<void> _edit() async {
    final c = TextEditingController(text: widget.x['cost'] == null ? '' : '${widget.x['cost']}'.split('.').first);
    String? err;
    await showDialog<void>(
      context: context,
      builder: (dc) => StatefulBuilder(
        builder: (dc, set) => AlertDialog(
          title: Text('Biaya perbaikan: ${widget.x['theme']}'),
          content: LabeledField(label: 'Perkiraan biaya (Rp)', controller: c, keyboard: TextInputType.number, error: err, helper: 'Kosongkan bila belum diketahui.'),
          actions: [
            TextButton(onPressed: () => Navigator.pop(dc), child: const Text('Batal')),
            FilledButton(
              onPressed: () async {
                final e = await widget.ctl.setCost('${widget.x['theme_id']}', c.text);
                if (e == null && dc.mounted) {
                  Navigator.pop(dc);
                } else {
                  set(() => err = e);
                }
              },
              child: const Text('Simpan biaya'),
            ),
          ],
        ),
      ),
    );
    c.dispose();
    if (_node.canRequestFocus && _node.context != null) _node.requestFocus();
  }

  @override
  Widget build(BuildContext context) {
    final x = widget.x;
    final critic = x['critic'] as Map?;
    final cost = x['cost'];
    return SoftCard(margin: const EdgeInsets.only(bottom: 8), padding: const EdgeInsets.all(Tok.s12), child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text('${widget.rank}. ${x['theme']}', style: ts(14, FontWeight.w700)),
        Text('Dampak: ${x['impact']} · ${x['unique_reviews']} ulasan unik', style: ts(13, FontWeight.w400)),
        Text(cost == null ? 'Biaya: belum diisi' : 'Biaya: ${rupiah('$cost')}', style: ts(13, FontWeight.w400, Tok.sub)),
        if (critic != null) ...[
          const SizedBox(height: 4),
          Row(children: [
            const Icon(Icons.fact_check_outlined, size: 16),
            const SizedBox(width: 4),
            Expanded(child: Text('Diperiksa Critic Agent: ${critic['final_verdict'] ?? '-'}${critic['corrected'] == true ? ' (klaim dikoreksi)' : ''}', style: ts(12, FontWeight.w600))),
          ]),
          if (critic['correction'] != null) Text('${critic['correction']}', style: ts(12, FontWeight.w400, Tok.sub)),
        ],
        Align(
          alignment: Alignment.centerLeft,
          child: TextButton(
            focusNode: _node,
            style: ButtonStyle(minimumSize: const WidgetStatePropertyAll(Size(48, 48)), foregroundColor: const WidgetStatePropertyAll(Tok.ink), textStyle: WidgetStatePropertyAll(ts(13, FontWeight.w600).copyWith(decoration: TextDecoration.underline))),
            onPressed: _edit,
            child: Text(cost == null ? 'Isi biaya' : 'Ubah biaya'),
          ),
        ),
      ]),
    );
  }
}

class _Hypothesis extends StatelessWidget {
  const _Hypothesis({required this.h, required this.ctl});
  final Json h;
  final PostCtl ctl;
  @override
  Widget build(BuildContext context) {
    final verdict = h['verdict'] as String?;
    List<Json> list(String k) => [for (final q in (h[k] as List? ?? const [])) q as Json];
    Widget quotes(String title, List<Json> qs) => qs.isEmpty
        ? const SizedBox.shrink()
        : Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Padding(padding: const EdgeInsets.only(top: 6), child: Text(title, style: ts(12, FontWeight.w700, Tok.sub))),
            for (final q in qs.take(3))
              Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Expanded(child: Text('"${q['quote']}"', style: ts(13, FontWeight.w400))),
                if (ctl.originOf('${q['review_id']}') != null) OriginLabel(ctl.originOf('${q['review_id']}')),
                RefLink(type: 'ulasan', id: '${q['review_id']}', label: 'Buka'),
              ]),
          ]);
    return SoftCard(margin: const EdgeInsets.only(bottom: 8), padding: const EdgeInsets.all(Tok.s12), child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text('${h['statement']}', style: ts(14, FontWeight.w600)),
        const SizedBox(height: 6),
        Wrap(spacing: 8, runSpacing: 4, children: [
          Pill(verdict ?? 'Belum dicocokkan dengan ulasan', dark: verdict == 'Didukung'),
          if (h['stale'] == true) const Pill('Usang: ada ulasan baru'),
        ]),
        if (h['note'] != null) Padding(padding: const EdgeInsets.only(top: 4), child: Text('${h['note']}', style: ts(13, FontWeight.w400, Tok.sub))),
        quotes('Mendukung', list('supporting')),
        quotes('Menyangkal', list('contradicting')),
      ]),
    );
  }
}
