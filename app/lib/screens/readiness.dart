import 'package:material_ui/material_ui.dart';

import '../core/analysis.dart';
import '../core/app_state.dart';
import '../core/models.dart';
import '../core/nav.dart';
import '../core/review.dart';
import '../core/theme.dart';
import '../ui/evidence.dart';
import '../ui/labels.dart';
import '../ui/mascot.dart';
import '../ui/widgets.dart';
import 'analysis.dart';
import 'chat.dart';
import 'compare.dart';
import 'profile.dart';
import 'real_test.dart';

const refTypeLabels = {
  'reaksi': 'Tanggapan persona',
  'hitungan': 'Hitungan',
  'pesaing': 'Pesaing',
  'pesan': 'Pesan',
  'hipotesis': 'Hipotesis',
  'uji_nyata': 'Uji pasar',
  'kriteria': 'Kriteria pemilik',
};

String dateOf(Object? x) => '${x ?? ''}'.split('T').first;

/// 02.5 as its own route (from "Lihat Rekomendasi Kesiapan").
class ReadinessScreen extends StatelessWidget {
  const ReadinessScreen({super.key, this.productId});
  final String? productId;
  @override
  Widget build(BuildContext context) => ScreenFrame(
        title: 'Rekomendasi Kesiapan',
        subtitle: 'Langkah 4 dari 4 · Reporting Agent',
        maxWidth: 1200,
        child: ReadinessBody(productId: productId),
      );
}

class ReadinessBody extends StatefulWidget {
  const ReadinessBody({super.key, this.productId});
  final String? productId;
  @override
  State<ReadinessBody> createState() => _ReadinessBodyState();
}

class _ReadinessBodyState extends State<ReadinessBody> with RouteAware {
  ReviewCtl? _ctl;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final r = ModalRoute.of(context);
    if (r != null) routeObserver.subscribe(this, r);
  }

  @override
  void didPopNext() => _ctl?.load(); // back from analysis / revision: facts may have changed


  @override
  void dispose() {
    routeObserver.unsubscribe(this);
    _ctl?.detach();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final app = AppScope.of(context);
    Product? p;
    for (final x in app.products) {
      if (x.id == (widget.productId ?? app.activeProduct?.id)) p = x;
    }
    if (p == null || app.business == null) return const NoProduct(what: 'Rekomendasi kesiapan butuh produk.');
    final prod = p;
    final ctl = app.reviewFor(prod);
    if (!identical(ctl, _ctl)) {
      _ctl?.detach();
      _ctl = ctl;
      WidgetsBinding.instance.addPostFrameCallback((_) => ctl.attach());
    }
    return Column(children: [
      ListenableBuilder(listenable: ctl, builder: (c, _) => ContextBar(product: prod, versionName: ctl.versionName)),
      const Divider(height: 1),
      Expanded(child: EvidenceScope(child: ListenableBuilder(listenable: ctl, builder: (c, _) => _View(key: ValueKey('${prod.id}/${ctl.versionNo}'), product: prod, ctl: ctl)))),
    ]);
  }
}

/// Which Kiki pose 02.5 shows (static poses; the full animation is U5). Priority, first match wins:
/// running = magnifier; just published = jumping; Siap Diluncurkan WITH a recorded real test = trophy (only a confirmed
/// achievement); chain held/failed/needs data, or a published result whose status is held back by missing evidence = confused; Revisi Dulu = supportive smile;
/// a plan with a priority step = pointing; otherwise sitting. The mascot box has a fixed size, so a pose change never moves the layout.
({MascotState state, String pose}) readinessMascot({
  required bool running,
  required bool celebrating,
  required String status,
  required bool hasMissing,
  required bool hasRealTest,
  required RecView view,
  required bool hasPlan,
}) {
  if (running) return (state: MascotState.thinking, pose: 'duduk');
  if (celebrating) return (state: MascotState.success, pose: 'duduk');
  if (status == readinessLevels.last && !hasMissing && hasRealTest) return (state: MascotState.idle, pose: 'piala');
  const stuck = {RecView.held, RecView.failed, RecView.needsData, RecView.notConfigured, RecView.analysisRequired};
  if (stuck.contains(view) || (hasMissing && view == RecView.published && status != readinessLevels.first)) return (state: MascotState.needsEvidence, pose: 'duduk');
  if (status == readinessLevels.first && view == RecView.published) return (state: MascotState.idle, pose: 'senang');
  if (hasPlan) return (state: MascotState.idle, pose: 'menunjuk');
  return (state: MascotState.idle, pose: 'duduk');
}

({MascotState state, String pose}) _mascotFor(ReviewCtl c) => readinessMascot(
    running: c.running, celebrating: c.celebrating, status: c.status, hasMissing: c.missing.isNotEmpty, hasRealTest: c.tests.isNotEmpty, view: c.view, hasPlan: c.steps.isNotEmpty);

class _View extends StatefulWidget {
  const _View({super.key, required this.product, required this.ctl});
  final Product product;
  final ReviewCtl ctl;
  @override
  State<_View> createState() => _ViewState();
}

class _ViewState extends State<_View> {
  final _testButton = FocusNode(debugLabel: 'catat-uji');
  late final HypothesisCtl _hyp = AppScope.read(context).hypothesesFor(widget.product, widget.ctl.versionNo);

  @override
  void initState() {
    super.initState();
    _hyp.load();
  }

  @override
  void dispose() {
    _testButton.dispose();
    super.dispose();
  }

  ReviewCtl get c => widget.ctl;

  void _openTests() => showRealTestPanel(context, c, widget.product, returnFocus: _testButton);

  void _revise() {
    final app = AppScope.read(context);
    final no = c.versionNo; // the version on screen is the base of the revision; the new version is analysed right away
    app.chooseVersion(widget.product.id, no);
    Navigator.of(context).push(MaterialPageRoute(
        builder: (_) => ProfileScreen(stage: widget.product.latest.stage, product: widget.product, versionNo: no, thenAnalyse: true)));
  }

  @override
  Widget build(BuildContext context) {
    final app = AppScope.of(context);
    final p = widget.product;
    final name = c.versionName ?? p.latest.name;
    final view = c.view;
    final pubRec = c.publishedRec;
    final head = <Widget>[
      _Header(ctl: c),
      const SizedBox(height: Tok.s16),
      if (c.loadError != null) ...[StateCard(kind: StateKind.failed, title: 'Rekomendasi belum dapat dimuat', body: c.loadError!, action: c.load, actionLabel: 'Muat ulang'), const SizedBox(height: Tok.s12)],
      if (c.actionError != null) ...[Notice(c.actionError!), const SizedBox(height: Tok.s12)],
      if (view == RecView.loading && c.loadError == null) StateCard(kind: StateKind.loading, title: 'Memuat rekomendasi kesiapan...'),
      if (c.readiness?['needs_retest'] == true) ...[
        Notice('Perlu diuji ulang. ${c.readiness?['needs_retest_reason'] ?? 'Isi versi ini berubah setelah analisis terakhir.'} Kesiapan di bawah belum menghitung hasil lama.',
            error: false,
            action: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => CompetitorScreen(productId: widget.product.id, autoStart: true))),
            actionLabel: 'Uji ulang'),
        const SizedBox(height: Tok.s12),
      ],
    ];
    final plan = <Widget>[if (c.steps.isNotEmpty) ...[_PlanCard(ctl: c, product: widget.product, onTest: _openTests), const SizedBox(height: Tok.s16)]];
    final status = <Widget>[if (c.readiness != null) ...[_StatusCard(ctl: c, name: name, versionNo: c.versionNo), const SizedBox(height: Tok.s16)]];
    final chain = <Widget>[..._chainState(context), if (pubRec != null) ..._published(context, pubRec), if (c.loadError == null && view != RecView.loading && view != RecView.failed) ..._hypotheses(), const SizedBox(height: Tok.s16)];
    final acts = <Widget>[
      if (view != RecView.loading) ..._actions(context, app, view),
      if (view != RecView.loading) ...[const SizedBox(height: Tok.s24), _DecisionCard(key: const ValueKey('decision-card'), ctl: c, productName: c.versionName ?? widget.product.latest.name)],
    ];
    const pad = EdgeInsets.fromLTRB(Tok.s20, Tok.s16, Tok.s20, Tok.s24);
    {
      // decided by the SCREEN width, not the column width: opening the side evidence panel narrows the column but must not
      // swap the layout (that would rebuild the cards and lose the focus origin and the decision form).
      if (MediaQuery.sizeOf(context).width < Tok.phoneBreakpoint) {
        return ListView(scrollCacheExtent: const ScrollCacheExtent.pixels(6000), padding: pad, children: [...head, ...plan, ...status, ...chain, ...acts]);
      }
      // desktop: the evidence-and-steps column on the left, status, actions and the owner's decision in a clear column on the right
      return ListView(scrollCacheExtent: const ScrollCacheExtent.pixels(6000), padding: pad, children: [
        ...head,
        Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Expanded(child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [...plan, ...chain])),
          const SizedBox(width: Tok.s24),
          SizedBox(width: 340, child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [...status, ...acts])),
        ]),
      ]);
    }
  }

  List<Widget> _chainState(BuildContext context) {
    final run = c.rec;
    final sp = const SizedBox(height: Tok.s16);
    switch (c.view) {
      case RecView.analysisRequired:
        return [
          Notice(c.analysis != null && runningStatuses.contains(c.analysis!['status'])
              ? 'Analisis versi ini masih berjalan. Rekomendasi disusun setelah tanggapan persona dan pesaing selesai.'
              : 'Analisis diperlukan. Rekomendasi hanya disusun dari analisis persona dan pesaing yang sudah selesai untuk versi ini.', error: false),
          const SizedBox(height: Tok.s8),
          SecondaryButton('Ke analisis versi ini', onPressed: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => CompetitorScreen(productId: widget.product.id)))),
          sp,
        ];
      case RecView.personal:
        return [
          const Notice('Analisis versi ini memakai mode pribadi. Rekomendasi disusun dari sesi Claude Code pemilik di laptop lewat '
              'sidekick.personal (peran reporting dan critic), bukan dari aplikasi. Hasil yang sudah diimpor tampil di sini.', error: false),
          sp,
        ];
      case RecView.none:
        return [
          Text('Reporting Agent menyusun draf dari tanggapan persona, pembanding, dan hipotesismu. Critic Agent memeriksanya terhadap sumber asli sebelum diterbitkan.',
              style: ts(14, FontWeight.w400, Tok.sub)),
          const SizedBox(height: Tok.s8),
          PrimaryButton('Susun Rekomendasi', busy: c.starting, onPressed: c.start),
          sp,
        ];
      case RecView.running:
        return [
          SoftCard(
            padding: const EdgeInsets.all(14),
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text('Rekomendasi sedang disusun', style: ts(13, FontWeight.w600)),
              const SizedBox(height: 6),
              for (final s in c.stages)
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: 2),
                  child: Row(children: [
                    const Icon(Icons.check_circle_outline, size: 18),
                    const SizedBox(width: 8),
                    Expanded(child: Text(s, style: ts(13, FontWeight.w400))),
                  ]),
                ),
              const SizedBox(height: 4),
              Row(children: [
                const SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2)),
                const SizedBox(width: 10),
                Expanded(child: Text(run?['status'] == 'menunggu_pemilik' ? 'Menunggu hasil sesi pribadi' : 'Langkah berikutnya sedang dikerjakan', style: ts(13, FontWeight.w400, Tok.sub))),
              ]),
            ]),
          ),
          sp,
        ];
      case RecView.held:
        return [
          Notice('Percobaan terbaru gagal dan tidak diterbitkan: ${_why(run)}'),
          _noValid(),
          const SizedBox(height: Tok.s8),
          SecondaryButton('Coba lagi (permintaan baru)', onPressed: c.starting ? null : c.retry),
          sp,
        ];
      case RecView.needsData:
        return [
          Notice('Bukti belum cukup untuk menerbitkan rekomendasi. Satu hal yang dibutuhkan:\n${plainText('${run?['data_question'] ?? ''}')}', error: false),
          _noValid(),
          const SizedBox(height: Tok.s8),
          SecondaryButton('Susun ulang setelah data ditambah', onPressed: c.starting ? null : c.retry),
          sp,
        ];
      case RecView.notConfigured:
        return [
          Notice('${run?['hold_reason'] ?? 'Layanan rekomendasi belum dikonfigurasi.'}'),
          const SizedBox(height: Tok.s8),
          Text('Kriteria, uji nyata, dan keputusanmu tetap tersimpan. Status di atas dihitung dari fakta tersimpan, bukan dari model.', style: ts(13, FontWeight.w400, Tok.sub)),
          const SizedBox(height: Tok.s8),
          SecondaryButton('Coba lagi', onPressed: c.starting ? null : c.retry),
          sp,
        ];
      case RecView.failed:
        return [
          Notice('Percobaan terbaru gagal: ${_why(run)}'),
          _noValid(),
          const SizedBox(height: Tok.s8),
          SecondaryButton('Coba lagi (permintaan baru)', onPressed: c.starting ? null : c.retry),
          sp,
        ];
      case RecView.published || RecView.loading:
        return const [];
    }
  }

  /// Technical detail is only in the server log; the owner reads one plain sentence and can retry.
  String _why(Json? run) => plainText('${run?['user_message'] ?? 'gangguan teknis pada pemeriksaan. Tidak ada yang hilang; coba lagi.'}');

  /// Under a failed/held attempt: the last valid result is shown below with its own label, or the plain fact that none exists yet.
  Widget _noValid() => Padding(
        padding: const EdgeInsets.only(top: 8),
        child: Text(c.publishedIsOlder ? 'Hasil sah terakhir tetap ditampilkan di bawah.' : 'Belum ada rekomendasi yang berhasil diterbitkan untuk versi ini.',
            style: ts(13, FontWeight.w400, Tok.sub)),
      );

  List<Widget> _published(BuildContext context, Json rec) {
    final claims = [for (final x in (rec['claims'] as List)) x as Json];
    final actions = [for (final x in (rec['actions'] as List? ?? const [])) x is Map ? '${x['what']}' : '$x'];
    final assumptions = [for (final x in (rec['assumptions'] as List? ?? const [])) '$x'];
    final reviews = c.publishedReviews;
    return [
      Semantics(header: true, child: Text(c.publishedIsOlder ? 'Rekomendasi terakhir berhasil' : 'Rekomendasi terbit', style: ts(16, FontWeight.w700))),
      const SizedBox(height: 4),
      Text('${rec['summary']}', style: ts(14, FontWeight.w400)),
      const SizedBox(height: Tok.s12),
      if (c.publishedIsOlder) ...[
        Notice('Versi ${c.versionNo}, diterbitkan ${dateOf(c.published?['finished_at'])}. Percobaan yang lebih baru gagal dan belum menggantikannya.', error: false),
        const SizedBox(height: Tok.s12),
      ],
      Wrap(spacing: 8, runSpacing: 4, children: [
        if (c.published?['mode'] == 'fixture') const OriginLabel('Data Demo'),
        Pill('Pendapat model: ${rec['model_status'] ?? '-'}'),
      ]),
      const SizedBox(height: Tok.s12),
      for (final k in claims) Padding(padding: const EdgeInsets.only(bottom: 10), child: _ClaimCard(claim: k)),
      _CriticSection(reviews: reviews),
      if (actions.isNotEmpty) ...[
        const SizedBox(height: Tok.s16),
        Semantics(header: true, child: Text('Langkah yang disarankan', style: ts(15, FontWeight.w700))),
        for (final a in actions) _bullet(a),
      ],
      if (assumptions.isNotEmpty) ...[
        const SizedBox(height: Tok.s12),
        Semantics(header: true, child: Text('Asumsi', style: ts(15, FontWeight.w700))),
        for (final a in assumptions) _bullet(a),
      ],
    ];
  }

  Widget _bullet(String t) => Padding(
        padding: const EdgeInsets.only(top: 4),
        child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text('•  ', style: ts(14, FontWeight.w400)),
          Expanded(child: Text(t, style: ts(14, FontWeight.w400))),
        ]),
      );

  List<Widget> _hypotheses() => [
        const SizedBox(height: Tok.s16),
        ListenableBuilder(
          listenable: _hyp,
          builder: (context, _) => Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Semantics(header: true, child: Text('Hipotesis untuk diuji (${_hyp.items.length})', style: ts(15, FontWeight.w700))),
            const SizedBox(height: 6),
            if (_hyp.error != null) Notice(_hyp.error!, action: _hyp.load, actionLabel: 'Muat ulang'),
            if (_hyp.loaded && _hyp.items.isEmpty)
              Text('Belum ada hipotesis. Simpan dugaan dari percakapan persona di tab Chat; hipotesis menjadi bahan uji pasar.', style: ts(13, FontWeight.w400, Tok.sub)),
            for (final h in _hyp.items)
              Container(
                margin: const EdgeInsets.only(bottom: 8),
                padding: const EdgeInsets.all(12),
                decoration: BoxDecoration(color: Tok.lavender, borderRadius: BorderRadius.circular(Tok.rCard)),
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Text('${h['statement']}', style: ts(14, FontWeight.w600)),
                  Text('Cara uji: tanyakan langsung ke calon pembeli nyata dan catat hasilnya lewat "Catat Uji Nyata".', style: ts(12, FontWeight.w400, Tok.sub)),
                  Wrap(spacing: 6, crossAxisAlignment: WrapCrossAlignment.center, children: [
                    for (final o in {for (final m in (h['supporting_messages'] as List? ?? const [])) if ((m as Map)['origin'] != null) m['origin']}) OriginLabel(o as String?),
                    RefLink(type: 'hipotesis', id: '${h['hypothesis_id']}', label: 'Buka hipotesis'),
                  ]),
                ]),
              ),
          ]),
        ),
      ];

  List<Widget> _actions(BuildContext context, AppState app, RecView view) {
    final multi = widget.product.versionCount > 1;
    return [
      PrimaryButton('Catat Uji Nyata', focusNode: _testButton, onPressed: _openTests),
      const SizedBox(height: Tok.s8),
      SecondaryButton('Revisi & Uji Ulang', onPressed: _revise),
      if (multi) ...[
        const SizedBox(height: Tok.s8),
        SecondaryButton('Bandingkan versi', onPressed: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => CompareScreen(productId: widget.product.id)))),
      ],
      const SizedBox(height: Tok.s8),
      SecondaryButton('Tanya Konsultasi', onPressed: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => ChatScreen(productId: widget.product.id, consult: true)))),
      if (view == RecView.published) ...[
        const SizedBox(height: Tok.s8),
        SecondaryButton('Susun ulang rekomendasi', onPressed: c.starting ? null : c.retry),
      ],
    ];
  }
}

class _Header extends StatelessWidget {
  const _Header({required this.ctl});
  final ReviewCtl ctl;
  @override
  Widget build(BuildContext context) {
    if (ctl.loadError != null || ctl.view == RecView.loading) return const SizedBox.shrink(); // the loading/failed card carries its own Kiki: one mascot per screen
    final m = _mascotFor(ctl);
    final text = switch (m.state) {
      MascotState.thinking => 'Rekomendasi sedang disusun dan diperiksa. Langkah yang selesai muncul di bawah.',
      MascotState.success => 'Rekomendasi sudah diperiksa Critic dan terbit.',
      MascotState.needsEvidence => ctl.view == RecView.published ? 'Rekomendasi terbit, tetapi status belum bisa naik: masih ada bukti yang kurang.' : 'Masih ada bukti atau langkah yang kurang. Lihat penjelasan di bawah.',
      MascotState.idle when m.pose == 'piala' => 'Siap Diluncurkan, didukung uji nyata yang tercatat. Keputusan tetap di tanganmu.',
      MascotState.idle when m.pose == 'senang' => 'Revisi dulu bukan akhir. Langkah di bawah menunjukkan apa yang perlu diperbaiki.',
      MascotState.idle when m.pose == 'menunjuk' => 'Mulai dari langkah pertama di bawah. Status kesiapan dihitung dari bukti yang tersimpan.',
      _ => 'Status kesiapan dihitung dari bukti yang tersimpan.',
    };
    // same pose, richer motion: points at the first step, supportive for Revisi Dulu, trophy only for a confirmed achievement, sad when the run failed
    final st = ctl.view == RecView.failed
        ? MascotState.error
        : m.state != MascotState.idle
            ? m.state
            : switch (m.pose) {
                'piala' => MascotState.trophy,
                'senang' => MascotState.supportive,
                'menunjuk' => MascotState.pointing,
                _ => MascotState.idle,
              };
    return KikiNote(state: st, pose: m.pose, text: text, playOnMount: st == MascotState.pointing || st == MascotState.supportive);
  }
}

class _StatusCard extends StatefulWidget {
  const _StatusCard({required this.ctl, required this.name, required this.versionNo});
  final ReviewCtl ctl;
  final String name;
  final int versionNo;
  @override
  State<_StatusCard> createState() => _StatusCardState();
}

class _StatusCardState extends State<_StatusCard> {
  bool _history = false;

  @override
  Widget build(BuildContext context) {
    final c = widget.ctl;
    final cur = readinessLevels.indexOf(c.status);
    final down = c.readiness?['downgrade_reason'] as String?;
    final cap = c.readiness?['cap_note'] as String?;
    return SoftCard(
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Semantics(header: true, child: Text('Status untuk ${widget.name} (versi ${widget.versionNo})', style: ts(15, FontWeight.w700))),
        const SizedBox(height: Tok.s12),
        LayoutBuilder(builder: (context, box) {
          final wide = box.maxWidth > 520;
          final steps = [for (var i = 0; i < 3; i++) _Level(label: readinessLevels[i], index: i, current: cur)];
          return wide
              ? Row(crossAxisAlignment: CrossAxisAlignment.start, children: [for (var i = 0; i < 3; i++) ...[if (i > 0) const SizedBox(width: 8), Expanded(child: steps[i])]])
              : Column(children: [for (var i = 0; i < 3; i++) ...[if (i > 0) const SizedBox(height: 6), steps[i]]]);
        }),
        if (down != null) ...[
          const SizedBox(height: Tok.s12),
          Notice('Status turun. $down', error: false),
        ],
        if (c.missing.isNotEmpty) ...[
          const SizedBox(height: Tok.s12),
          Text('Data yang masih kurang', style: ts(13, FontWeight.w600)),
          for (final m in c.missing) _line(Icons.error_outline, m),
        ],
        if (c.reasons.isNotEmpty) ...[
          const SizedBox(height: Tok.s12),
          Text('Alasan', style: ts(13, FontWeight.w600)),
          for (final r in c.reasons) _line(Icons.subdirectory_arrow_right, r),
        ],
        if (cap != null && c.reasons.isEmpty) ...[const SizedBox(height: 8), Text(cap, style: ts(12, FontWeight.w400, Tok.sub))],
        const SizedBox(height: 4),
        LinkButton(_history ? 'Sembunyikan riwayat status' : 'Riwayat status (${c.history.length})', align: Alignment.centerLeft, onPressed: () => setState(() => _history = !_history)),
        if (_history)
          for (final h in c.history)
            Padding(
              padding: const EdgeInsets.only(bottom: 6),
              child: Text(
                  '${dateOf(h['assessed_at'])} · ${h['status']}${h['previous_status'] != null ? ' (sebelumnya ${h['previous_status']})' : ''}'
                  '${h['downgrade_reason'] != null ? '\n${h['downgrade_reason']}' : ''}',
                  style: ts(12, FontWeight.w400, Tok.sub)),
            ),
      ]),
    );
  }

  Widget _line(IconData i, String t) => Padding(
        padding: const EdgeInsets.only(top: 4),
        child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Icon(i, size: 16),
          const SizedBox(width: 6),
          Expanded(child: Text(t, style: ts(13, FontWeight.w400))),
        ]),
      );
}

/// One level of the three-level scale. Current = filled + "Status saat ini"; reached = check; not reached = outline.
class _Level extends StatelessWidget {
  const _Level({required this.label, required this.index, required this.current});
  final String label;
  final int index, current;
  @override
  Widget build(BuildContext context) {
    final isCur = index == current;
    final reached = index < current;
    return Semantics(
      label: '$label, ${isCur ? 'status saat ini' : reached ? 'terlewati' : 'belum tercapai'}',
      excludeSemantics: true,
      child: Container(
        width: double.infinity,
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
        decoration: BoxDecoration(
            color: isCur ? Tok.mint : Tok.white,
            borderRadius: BorderRadius.circular(Tok.rButton),
            border: Border.all(color: isCur ? Tok.greenText : Tok.line, width: isCur ? 2 : 1.2)),
        child: Row(children: [
          Icon(isCur ? Icons.radio_button_checked : reached ? Icons.check_circle_outline : Icons.radio_button_unchecked, size: 18, color: isCur ? Tok.greenText : (reached ? Tok.ink : Tok.sub)),
          const SizedBox(width: 8),
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(label, style: ts(13, isCur ? FontWeight.w700 : FontWeight.w500, isCur ? Tok.ink : Tok.sub)),
              if (isCur) Text('Status saat ini', style: ts(11, FontWeight.w600, Tok.greenText)),
            ]),
          ),
        ]),
      ),
    );
  }
}

class _ClaimCard extends StatelessWidget {
  const _ClaimCard({required this.claim});
  final Json claim;
  @override
  Widget build(BuildContext context) {
    final orig = claim['original_text'] as String?;
    final corr = claim['correction'] as String?;
    final lowered = claim['lowered'] == true;
    final refs = [for (final r in (claim['refs'] as List? ?? const [])) r as Map];
    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
          color: lowered ? Tok.group : Tok.white,
          border: Border.all(color: lowered ? Tok.brown700 : Tok.divider, width: lowered ? 1.5 : 1),
          borderRadius: BorderRadius.circular(Tok.rCard)),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        if (lowered) const Padding(padding: EdgeInsets.only(bottom: 6), child: Pill('Keyakinan diturunkan', dark: true)),
        Text('${claim['text']}', style: ts(14, FontWeight.w600)),
        if (claim['supported'] == false)
          Padding(padding: const EdgeInsets.only(top: 6), child: Text('Belum didukung bukti: ${claim['support_note'] ?? 'tanpa rujukan'}', style: ts(13, FontWeight.w500, Tok.error))),
        if (orig != null && orig != claim['text'])
          Padding(padding: const EdgeInsets.only(top: 8), child: Text('Teks awal (sebelum revisi): $orig', style: ts(12, FontWeight.w400, Tok.sub))),
        if (corr != null)
          Padding(padding: const EdgeInsets.only(top: 6), child: Text('Koreksi Critic: $corr', style: ts(13, FontWeight.w500))),
        if (claim['reason'] != null)
          Padding(padding: const EdgeInsets.only(top: 6), child: Text('Alasan: ${claim['reason']}', style: ts(13, FontWeight.w400))),
        if (refs.isNotEmpty) ...[
          const SizedBox(height: 6),
          Wrap(spacing: 4, runSpacing: 0, crossAxisAlignment: WrapCrossAlignment.center, children: [
            for (var i = 0; i < refs.length; i++) RefLink(type: '${refs[i]['type']}', id: '${refs[i]['id']}', label: _refLabel(refs, i)),
          ]),
        ],
      ]),
    );
  }
}

/// "Tanggapan persona 2" only when the claim has several refs of the same type.
String _refLabel(List<Map> refs, int i) {
  final t = refs[i]['type'];
  final same = [for (var j = 0; j < refs.length; j++) if (refs[j]['type'] == t) j];
  final base = '${refTypeLabels[t] ?? t}';
  return same.length < 2 ? base : '$base ${same.indexOf(i) + 1}';
}

class _CriticSection extends StatelessWidget {
  const _CriticSection({required this.reviews});
  final List<Json> reviews;
  @override
  Widget build(BuildContext context) {
    if (reviews.isEmpty) return const SizedBox.shrink();
    return Container(
      margin: const EdgeInsets.only(top: Tok.s8),
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(color: Tok.white, border: Border.all(color: Tok.mintStroke, width: 1.5), borderRadius: BorderRadius.circular(Tok.rCard)),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Semantics(header: true, child: Text('Pemeriksaan Critic Agent', style: ts(15, FontWeight.w700))),
        for (final r in reviews) ..._review(r),
      ]),
    );
  }

  List<Widget> _review(Json r) {
    final bad = [for (final d in (r['deterministic'] as List? ?? const [])) if ((d as Map)['ok'] == false) d];
    final objs = [for (final o in (r['objections'] as List? ?? const [])) o as Map];
    final tightened = r['model_verdict'] != null && r['model_verdict'] != r['verdict'];
    if (r['status'] == 'gagal') {
      return [const SizedBox(height: 8), Text('Pemeriksaan ke-${r['attempt']} gagal: ${r['failure_reason']}', style: ts(13, FontWeight.w500, Tok.error))];
    }
    return [
      const SizedBox(height: 10),
      Text('Pemeriksaan ke-${r['attempt']}: ${r['verdict']}', style: ts(14, FontWeight.w700)),
      if (tightened)
        Padding(
            padding: const EdgeInsets.only(top: 4),
            child: Text('Putusan model: ${r['model_verdict']}. Pemeriksaan Python memperketatnya menjadi ${r['verdict']}.', style: ts(13, FontWeight.w500))),
      for (final x in (r['reasons'] as List? ?? const []))
        Padding(
          padding: const EdgeInsets.only(top: 4),
          child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Icon(tightened || bad.isNotEmpty ? Icons.priority_high : Icons.check, size: 16),
            const SizedBox(width: 6),
            Expanded(child: Text('$x', style: ts(13, FontWeight.w400))),
          ]),
        ),
      if (bad.isNotEmpty) ...[
        const SizedBox(height: 6),
        Text('Yang diperketat pemeriksaan Python', style: ts(12, FontWeight.w600, Tok.sub)),
        for (final d in bad) Text('• ${d['detail']}', style: ts(13, FontWeight.w400)),
      ],
      if (objs.isNotEmpty) ...[
        const SizedBox(height: 6),
        Text('Keberatan', style: ts(12, FontWeight.w600, Tok.sub)),
        for (final o in objs)
          Padding(
            padding: const EdgeInsets.only(top: 2),
            child: Wrap(crossAxisAlignment: WrapCrossAlignment.center, spacing: 6, children: [
              if (o['important'] == true) const Pill('Penting', dark: true),
              Text('${o['text']}', style: ts(13, FontWeight.w400)),
              if (o['ref'] is Map) RefLink(type: '${(o['ref'] as Map)['type']}', id: '${(o['ref'] as Map)['id']}', label: 'Buka rujukan'),
            ]),
          ),
      ],
      if (r['data_question'] != null) Padding(padding: const EdgeInsets.only(top: 6), child: Text('Pertanyaan data: ${r['data_question']}', style: ts(13, FontWeight.w600))),
    ];
  }
}

const _decisionChoices = [
  ('revisi', 'Revisi produk'),
  ('uji_terbatas', 'Jalankan uji pasar terbatas'),
  ('luncurkan', 'Luncurkan'),
  ('tahan', 'Tahan dulu'),
  ('sendiri', 'Tulis sendiri'),
];

/// F13: the owner's decision, recorded separately from the status. It never changes the status.
class _DecisionCard extends StatefulWidget {
  const _DecisionCard({super.key, required this.ctl, required this.productName});
  final ReviewCtl ctl;
  final String productName;
  @override
  State<_DecisionCard> createState() => _DecisionCardState();
}

/// The one conflict rule, used when a choice is pressed and again when it is saved: launching while the AI status is
/// lower than Siap Diluncurkan needs an explicit confirmation. Other choices (including a limited market test) never conflict.
/// Up to 3 short, cleaned lines saying why the status is not higher: missing evidence first, else the reasons,
/// else the model's downgrade reason. Empty only when the server gave nothing (the dialog then shows a fallback).
List<String> decisionGaps(ReviewCtl c) {
  final raw = c.missing.isNotEmpty ? c.missing : c.reasons;
  final down = c.readiness?['downgrade_reason'];
  final src = raw.isNotEmpty ? raw : [if (down is String) down];
  String shorten(String t) => t.length <= 120 ? t : '${t.substring(0, 117).replaceFirst(RegExp(r'\s+\S*$'), '')}…';
  return [for (final x in src) shorten(plainText(x))].where((x) => x.isNotEmpty).take(3).toList();
}

bool decisionConflicts(String choice, String status) => choice == 'luncurkan' && status != readinessLevels.last;

class _DecisionCardState extends State<_DecisionCard> {
  String? _choice;
  String? _confirmed; // what the owner confirmed: choice|status|version, so a changed status or version asks again
  final _own = TextEditingController(), _note = TextEditingController();
  String? _err, _saved;
  final _saveFocus = FocusNode();
  bool _sending = false, _asking = false;

  @override
  void dispose() {
    _saveFocus.dispose();
    _own.dispose();
    _note.dispose();
    super.dispose();
  }

  String _stamp(String choice) => '$choice|${widget.ctl.status}|${widget.ctl.versionNo}';
  bool _needsAsk(String choice) => decisionConflicts(choice, widget.ctl.status) && _confirmed != _stamp(choice);
  String _label(String key) => key == 'sendiri' ? _own.text.trim() : _decisionChoices.firstWhere((e) => e.$1 == key).$2;

  Future<bool> _ask(String key) async {
    final c = widget.ctl;
    if (_asking) return false;
    _asking = true;
    final ok = await showDialog<bool>(
      context: context,
      builder: (_) => _ConflictDialog(name: widget.productName, versionNo: c.versionNo, status: c.status, choice: _label(key), missing: decisionGaps(c)),
    );
    _asking = false;
    if (ok == true) _confirmed = _stamp(key);
    return ok == true;
  }

  /// A pressed choice that conflicts with the AI status asks first; it only counts as chosen once confirmed.
  Future<void> _pick(String key) async {
    if (_asking) return;
    if (_needsAsk(key) && !await _ask(key)) return; // cancel: the earlier choice and the note stay
    if (!mounted) return;
    setState(() {
      _choice = key;
      _saved = null;
    });
  }

  Future<void> _save() async {
    if (_sending || _asking) return; // a conflict dialog is open: more taps are ignored, not read as Cancel
    final key = _choice!;
    final label = _label(key);
    if (label.isEmpty) {
      setState(() => _err = 'Tulis keputusanmu dengan kata-katamu sendiri.');
      return;
    }
    // status or version changed since the confirmation (readiness reloaded): still a conflict -> ask again
    if (_needsAsk(key) && !await _ask(key)) {
      if (mounted) {
        setState(() => _choice = null);
        _saveFocus.requestFocus();
      }
      return;
    }
    if (_sending || !mounted) return;
    _sending = true;
    final e = await widget.ctl.addDecision(label, _note.text);
    _sending = false;
    if (!mounted) return;
    setState(() {
      _err = e;
      if (e == null) {
        _saved = 'Keputusan "$label" tercatat. Status kesiapan tidak berubah.';
        _choice = null;
        _confirmed = null;
        _own.clear();
        _note.clear();
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final c = widget.ctl;
    final lower = c.status != readinessLevels.last;
    return SoftCard(
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Semantics(header: true, child: Text('Keputusanmu', style: ts(15, FontWeight.w700))),
        const SizedBox(height: 2),
        Text('Keputusan ada di tanganmu dan dicatat terpisah dari status. Mencatatnya tidak mengubah status kesiapan.', style: ts(12, FontWeight.w400, Tok.sub)),
        const SizedBox(height: Tok.s12),
        Wrap(spacing: 8, runSpacing: 8, children: [
          for (final d in _decisionChoices)
            ChoiceChip(
              key: Key('decision-${d.$1}'),
              label: Text(d.$2),
              selected: _choice == d.$1,
              onSelected: (_) => _pick(d.$1),
            ),
        ]),
        if (_choice != null) ...[
          const SizedBox(height: Tok.s12),
          if (_choice == 'luncurkan' && lower)
            Padding(
              padding: const EdgeInsets.only(bottom: Tok.s12),
              child: Text('Kamu sudah mengonfirmasi memilih Luncurkan meski status saat ini ${c.status}, bukan Siap Diluncurkan.', style: ts(12, FontWeight.w400, Tok.sub)),
            ),
          if (_choice == 'sendiri') ...[
            LabeledField(label: 'Keputusanmu', controller: _own, fieldKey: const Key('decision-own'), hint: 'Contoh: tunggu hasil uji minggu depan'),
            const SizedBox(height: Tok.s12),
          ],
          LabeledField(label: 'Catatan (opsional)', controller: _note, maxLines: 3),
          const SizedBox(height: Tok.s12),
          PrimaryButton('Catat keputusan', busy: c.saving, focusNode: _saveFocus, onPressed: _save),
        ],
        if (_err != null) Padding(padding: const EdgeInsets.only(top: 8), child: Notice(_err!)),
        if (_saved != null) Padding(padding: const EdgeInsets.only(top: 8), child: Notice(_saved!, error: false)),
        if (c.decisions.isNotEmpty) ...[
          const SizedBox(height: Tok.s12),
          Text('Keputusan tercatat', style: ts(13, FontWeight.w600)),
          for (final d in c.decisions.reversed)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text('${dateOf(d['created_at'])} · ${d['action']}${d['note'] != null ? ' — ${d['note']}' : ''}', style: ts(13, FontWeight.w400)),
            ),
        ],
      ]),
    );
  }
}

/// The owner's choice differs from the AI status. Default focus is the non-destructive "Kembali meninjau";
/// Escape, a tap outside and Android back all pop with null = cancel. Scrolls when long (390 px, large text).
class _ConflictDialog extends StatelessWidget {
  const _ConflictDialog({required this.name, required this.versionNo, required this.status, required this.choice, required this.missing});
  final String name, status, choice;
  final int versionNo;
  final List<String> missing;

  Widget _row(String label, String value) => Padding(
        padding: const EdgeInsets.only(bottom: Tok.s12),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(label, style: ts(12, FontWeight.w400, Tok.sub)),
          Text(value, style: ts(14, FontWeight.w600)),
        ]),
      );

  @override
  Widget build(BuildContext context) => AlertDialog(
        backgroundColor: Tok.white,
        title: Semantics(header: true, child: Text('Tetap pilih $choice untuk $name V$versionNo?', style: ts(17, FontWeight.w700))),
        scrollable: true,
        content: Column(crossAxisAlignment: CrossAxisAlignment.start, mainAxisSize: MainAxisSize.min, children: [
          _row('Rekomendasi saat ini', status),
          Text('Bukti yang masih kurang untuk versi ini', style: ts(12, FontWeight.w400, Tok.sub)),
          for (final m in (missing.isEmpty ? ['Lihat alasan status di halaman ini'] : missing))
            Padding(padding: const EdgeInsets.only(top: 4), child: Text('• $m', style: ts(14, FontWeight.w400))),
          const SizedBox(height: Tok.s12),
          Text('Kamu tetap boleh memilihnya. Keputusan ini disimpan terpisah dan tidak mengubah status dari AI.', style: ts(12, FontWeight.w400, Tok.sub)),
        ]),
        actions: [
          Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            TextButton(autofocus: true, style: buttonStyle(filled: false), onPressed: () => Navigator.of(context).pop(false), child: const Text('Kembali meninjau', textAlign: TextAlign.center)),
            const SizedBox(height: 8),
            FilledButton(style: buttonStyle(filled: true), onPressed: () => Navigator.of(context).pop(true), child: Text('Tetap pilih $choice', textAlign: TextAlign.center)),
          ]),
        ],
      );
}

/// "Langkah berikutnya": 1-3 proposed experiments from the evidence of the active version. What to do, why (with the
/// evidence it rests on) and how the result will be known, each with the action that opens the right screen.
class _PlanCard extends StatelessWidget {
  const _PlanCard({required this.ctl, required this.product, required this.onTest});
  final ReviewCtl ctl;
  final Product product;
  final VoidCallback onTest;

  void _go(BuildContext context, Json step) {
    final kind = (step['action'] as Map)['kind'];
    switch (kind) {
      case 'real_test':
        onTest();
      case 'edit_version':
        final no = ctl.versionNo;
        AppScope.read(context).chooseVersion(product.id, no);
        Navigator.of(context).push(MaterialPageRoute(builder: (_) => ProfileScreen(stage: product.latest.stage, product: product, versionNo: no, edit: true)));
      case 'analysis':
        Navigator.of(context).push(MaterialPageRoute(builder: (_) => CompetitorScreen(productId: product.id)));
    }
  }

  @override
  Widget build(BuildContext context) {
    final steps = ctl.steps;
    return SoftCard(
      tint: true,
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Semantics(header: true, child: Text('Langkah berikutnya', style: ts(16, FontWeight.w700))),
        const SizedBox(height: 4),
        Text(plainText('${ctl.plan?['label'] ?? ''}'), style: ts(12, FontWeight.w400, Tok.sub)),
        for (var i = 0; i < steps.length; i++) ...[
          const SizedBox(height: Tok.s12),
          _stepCard(context, i + 1, steps[i]),
        ],
      ]),
    );
  }

  Widget _stepCard(BuildContext context, int n, Json s) {
    final ev = s['evidence'] as Map?;
    final action = s['action'] as Map;
    final label = action['kind'] == 'evidence' ? null : '${action['label']}'; // an evidence step opens its evidence via the link below
    Widget line(String head, String body) => Padding(
          padding: const EdgeInsets.only(top: 6),
          child: Text.rich(TextSpan(children: [TextSpan(text: '$head ', style: ts(13, FontWeight.w700)), TextSpan(text: plainText(body), style: ts(13, FontWeight.w400))])),
        );
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(color: Tok.white, borderRadius: BorderRadius.circular(Tok.rButton + 2), border: Border.all(color: n == 1 ? Tok.greenText : Tok.mintLine, width: n == 1 ? 2 : 1.2)),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Semantics(header: true, child: Text('$n. ${plainText('${s['what']}')}', style: ts(14, FontWeight.w600))),
        line('Mengapa:', '${s['why']}'),
        line('Cara tahu hasilnya:', '${s['measure']}'),
        const SizedBox(height: 8),
        Wrap(spacing: 8, runSpacing: 4, crossAxisAlignment: WrapCrossAlignment.center, children: [
          if (label != null) SizedBox(width: 280, child: n == 1 ? PrimaryButton(label, onPressed: () => _go(context, s)) : SecondaryButton(label, onPressed: () => _go(context, s))),
          if (ev != null) RefLink(type: '${ev['type']}', id: '${ev['id']}', label: 'Lihat bukti'),
        ]),
      ]),
    );
  }
}
