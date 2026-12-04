import 'package:material_ui/material_ui.dart';
import 'package:url_launcher/url_launcher.dart';

import '../core/analysis.dart';
import '../core/app_state.dart';
import '../core/models.dart';
import '../core/theme.dart';
import '../ui/evidence.dart';
import '../ui/labels.dart';
import '../ui/mascot.dart';
import '../ui/widgets.dart';
import 'home.dart';
import 'profile.dart';
import 'reactions.dart';
import 'readiness.dart';

/// Resolves the product (given or active), its selected version's controller, and keeps the controller
/// attached (polling) only while this widget is on screen.
class AnalysisHost extends StatefulWidget {
  const AnalysisHost({super.key, this.productId, this.autoStart = false, required this.empty, required this.builder});
  final String? productId;
  final bool autoStart;
  final Widget empty;
  final Widget Function(BuildContext, Product, AnalysisCtl) builder;
  @override
  State<AnalysisHost> createState() => _AnalysisHostState();
}

class _AnalysisHostState extends State<AnalysisHost> {
  AnalysisCtl? _ctl;

  @override
  void dispose() {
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
    if (p == null || app.business == null) return widget.empty;
    final prod = p;
    final ctl = app.analysisFor(prod);
    if (!identical(ctl, _ctl)) {
      _ctl?.detach();
      _ctl = ctl;
      if (widget.autoStart) ctl.autoStart = true;
      WidgetsBinding.instance.addPostFrameCallback((_) => ctl.attach());
    }
    return Column(children: [
      ContextBar(product: prod, versionName: ctl.version?.name),
      const Divider(height: 1),
      Expanded(child: EvidenceScope(child: ListenableBuilder(listenable: ctl, builder: (c, _) => widget.builder(c, prod, ctl)))),
    ]);
  }
}

MascotState mascotOf(AnalysisCtl c) => switch (c.mascot) {
      'thinking' => MascotState.thinking,
      'success' => MascotState.success,
      'needsEvidence' => MascotState.needsEvidence,
      _ => MascotState.idle,
    };

String stepLabel(String step, int personaIndex) {
  if (step == 'riset') return 'Riset pesaing';
  if (step == 'kohort') return 'Membentuk persona';
  if (step == 'layanan') return 'Layanan analisis';
  if (step.startsWith('persona:')) return 'Tanggapan persona $personaIndex';
  return 'Sistem';
}

/// "Perlu diuji ulang": the version was edited after this result; says why and offers the retest.
class RetestBanner extends StatelessWidget {
  const RetestBanner({super.key, required this.ctl});
  final AnalysisCtl ctl;
  @override
  Widget build(BuildContext context) => Notice('Perlu diuji ulang. ${ctl.retestReason} Hasil di bawah dibuat untuk isi lama, bukan isi versi sekarang.',
      error: false, action: ctl.starting ? null : ctl.start, actionLabel: 'Uji ulang');
}

/// 02.2 as its own route (after saving a profile, or from the product).
class CompetitorScreen extends StatelessWidget {
  const CompetitorScreen({super.key, this.productId, this.autoStart = false});
  final String? productId;

  /// Start the analysis on arrival (revise-and-retest, "Uji versi ini"); a current saved result is opened instead, with no new run.
  final bool autoStart;
  @override
  Widget build(BuildContext context) => ScreenFrame(
        title: 'Perbandingan Pesaing',
        subtitle: 'Langkah 2 dari 4 · Market Research Agent',
        maxWidth: 1040,
        child: CompetitorBody(productId: productId, autoStart: autoStart),
      );
}

/// Content of 02.2 (also the "Uji Produk" tab).
class CompetitorBody extends StatelessWidget {
  const CompetitorBody({super.key, this.productId, this.autoStart = false});
  final String? productId;
  final bool autoStart;
  @override
  Widget build(BuildContext context) => AnalysisHost(
        productId: productId,
        autoStart: autoStart,
        empty: const NoProduct(what: 'Perbandingan pesaing butuh produk.'),
        builder: (c, p, ctl) => _CompetitorView(product: p, ctl: ctl),
      );
}

class _CompetitorView extends StatelessWidget {
  const _CompetitorView({required this.product, required this.ctl});
  final Product product;
  final AnalysisCtl ctl;

  @override
  Widget build(BuildContext context) {
    final app = AppScope.of(context);
    final no = app.versionNoFor(product);
    final latest = no == product.latest.versionNo;
    final run = ctl.run;
    final children = <Widget>[
      _Header(ctl: ctl, name: ctl.version?.name ?? product.latest.name, latest: latest),
      const SizedBox(height: Tok.s16),
      if (ctl.loadError != null) ...[StateCard(kind: StateKind.failed, title: 'Riset pesaing belum dapat dimuat', body: ctl.loadError!, action: ctl.load, actionLabel: 'Muat ulang'), const SizedBox(height: Tok.s12)],
      if (ctl.actionError != null) ...[Notice(ctl.actionError!), const SizedBox(height: Tok.s12)],
      if (ctl.needsRetest && !ctl.running) ...[RetestBanner(ctl: ctl), const SizedBox(height: Tok.s12)],
      if (!ctl.loaded && ctl.loadError == null) StateCard(kind: StateKind.loading, title: 'Memuat hasil analisis...'),
      if (ctl.loaded && run == null) ..._notStarted(context, latest),
      if (run != null && !ctl.notConfigured) ...[_Steps(ctl: ctl), const SizedBox(height: Tok.s16)], // not-configured: the notice below says it once
      if (run != null && ctl.terminal) ..._outcome(context),
    ];
    // short lists: build everything so keyboard Tab reaches the primary action below the fold
    return ListView(scrollCacheExtent: const ScrollCacheExtent.pixels(6000), padding: const EdgeInsets.fromLTRB(Tok.s20, Tok.s16, Tok.s20, Tok.s24), children: children);
  }

  List<Widget> _notStarted(BuildContext context, bool latest) => [
        Text('Profil versi ini tersimpan. Analisis mencari pembanding nyata, lalu membentuk persona calon pembeli. '
            'Tidak ada hasil contoh yang dipakai untuk produk yang kamu ketik sendiri.',
            style: ts(14, FontWeight.w400, Tok.sub)),
        const SizedBox(height: Tok.s16),
        PrimaryButton('Uji versi ini', busy: ctl.starting, onPressed: ctl.start),
      ];

  List<Widget> _outcome(BuildContext context) {
    final status = ctl.status;
    final w = <Widget>[];
    if (ctl.notConfigured) {
      w.addAll([
        Notice('${ctl.run!['failure_reason'] ?? 'Layanan analisis belum dikonfigurasi.'}'),
        const SizedBox(height: Tok.s8),
        Text('Profil produkmu tetap tersimpan, tetapi belum ada hasil analisis dan tidak ada hasil contoh yang ditampilkan.',
            style: ts(14, FontWeight.w400, Tok.sub)),
        const SizedBox(height: Tok.s16),
        PrimaryButton('Coba lagi', busy: ctl.starting, onPressed: ctl.retry),
        const SizedBox(height: Tok.s8),
        SecondaryButton('Lihat atau ubah profil produk', onPressed: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => ProductDetailScreen(productId: product.id)))),
        const SizedBox(height: Tok.s8),
        SecondaryButton('Catat kriteria dan uji nyata', onPressed: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => ReadinessScreen(productId: product.id)))),
      ]);
      return w;
    }
    if (status == 'gagal') {
      w.addAll([
        Notice('${ctl.run!['failure_reason'] ?? 'Analisis gagal.'} Hasil yang sudah ada tetap tersimpan.'),
        const SizedBox(height: Tok.s8),
        if (ctl.run!['can_retry'] == true) PrimaryButton('Coba lagi langkah yang gagal', busy: ctl.busy, onPressed: ctl.retry),
        if (ctl.run!['can_retry'] != true && ctl.isPersonal)
          Notice('${ctl.run!['retry_action']}', error: false),
        const SizedBox(height: Tok.s16),
      ]);
    } else if (status == 'sebagian' && !_researchFailed) {
      w.addAll([
        Notice('Sebagian langkah gagal. Yang sudah selesai tetap ditampilkan; hanya langkah yang gagal diulang.', error: false),
        const SizedBox(height: Tok.s8),
        if (ctl.run!['can_retry'] == true) SecondaryButton('Coba lagi langkah yang gagal', onPressed: ctl.busy ? null : ctl.retry),
        const SizedBox(height: Tok.s16),
      ]);
    }
    final comps = ctl.comps;
    final rs = comps?['research_status'];
    if (comps != null && rs == 'none_verified') {
      w.addAll(_noneVerified(context, comps));
    } else if (comps != null && _researchFailed) {
      w.addAll(_researchError(comps));
    } else if (comps != null) {
      w.addAll(_results(context, comps));
    }
    w.addAll([
      const SizedBox(height: Tok.s16),
      // one primary action per screen: after a research failure (or an empty result that can be widened) that action is primary
      ActionWidth(
        child: _researchFailed || ctl.comps?['can_expand'] == true
            ? SecondaryButton('Lihat tanggapan persona',
                onPressed: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => ReactionsScreen(productId: product.id))))
            : PrimaryButton('Lihat tanggapan persona',
                onPressed: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => ReactionsScreen(productId: product.id)))),
      ),
    ]);
    return w;
  }

  bool get _researchFailed => const {'search_failed', 'fetch_failed', 'extract_failed'}.contains(ctl.comps?['research_status']);

  /// F03 none_verified: nothing could be verified. No invented competitors; say what was searched, then offer the
  /// next step: widen the area (research only, personas are kept) or sharpen the profile.
  List<Widget> _noneVerified(BuildContext context, Json comps) {
    final search = comps['search'] as Map? ?? const {};
    final wide = search['scope'] == 'wide';
    return [
      Notice('${comps['research_message'] ?? 'Belum menemukan pesaing yang dapat diverifikasi.'}', error: false),
      if (search['area'] != null || search['category'] != null) ...[
        const SizedBox(height: Tok.s8),
        if (search['area'] != null) Text('Area dicari: ${search['area']}', style: ts(13, FontWeight.w600)),
        if (search['category'] != null) Text('Kategori dicari: ${search['category']}', style: ts(13, FontWeight.w600)),
        if (wide) Text('Sudah diperluas ke wilayah sekitar (kota/kabupaten).', style: ts(13, FontWeight.w400, Tok.sub)),
      ],
      if (comps['suggestion'] != null) ...[const SizedBox(height: Tok.s8), Text('${comps['suggestion']}', style: ts(14, FontWeight.w400, Tok.sub))],
      if (ctl.actionError != null) ...[const SizedBox(height: Tok.s8), Notice(ctl.actionError!)],
      const SizedBox(height: Tok.s12),
      if (comps['can_expand'] == true) ...[
        PrimaryButton('Perluas area pencarian', busy: ctl.busy, onPressed: ctl.expand),
        const SizedBox(height: Tok.s8),
      ],
      SecondaryButton('Perjelas kategori/lokasi',
          onPressed: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => ProfileScreen(stage: product.latest.stage, product: product)))),
    ];
  }

  /// Search / Fetch / extraction failed: name the cause; retry repeats research only (personas are kept).
  List<Widget> _researchError(Json comps) => [
        Notice('${comps['research_message'] ?? 'Riset pesaing gagal.'} Persona tidak ikut diulang.'),
        const SizedBox(height: Tok.s8),
        if (ctl.run?['can_retry'] == true) PrimaryButton('Ulangi riset pesaing', busy: ctl.busy, onPressed: ctl.retry),
      ];

  List<Widget> _results(BuildContext context, Json comps) {
    final prod = comps['product'] as Map? ?? const {};
    final cmp = comps['comparison'] as Map?;
    final limits = comps['limits'];
    final offers = ctl.offers;
    final low = cmp?['low'], high = cmp?['high'];
    final nu = prod['normalized_unit'] ?? '';
    final summary = comps['summary'] as Map?;
    final noPrice = offers.where((o) => o['origin_price'] == null && o['business_name'] != null).length;
    return [
      SoftCard(
        tint: true,
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text('Posisi harga kamu', style: ts(12, FontWeight.w600, Tok.sub)),
          Text(priceWithUnit('${prod['price']}', '${prod['unit']}'), style: ts(20, FontWeight.w700)),
          if (prod['normalized_price'] != null) Text('Setara ${rupiah('${prod['normalized_price']}')} per $nu', style: ts(13, FontWeight.w400, Tok.sub)),
          if (cmp != null) ...[
            const SizedBox(height: 8),
            if (cmp['indicative'] == true) const Pill('Indikatif'),
            if (low != null && high != null) ...[
              const SizedBox(height: 6),
              Text(cmp['indicative'] == true ? 'Satu pembanding sepadan: ${rupiah('$low')} per $nu (titik, bukan kisaran)' : 'Kisaran pembanding sepadan: ${rupiah('$low')} sampai ${rupiah('$high')} per $nu', style: ts(14, FontWeight.w600)),
            ],
            if (cmp['note'] != null) ...[const SizedBox(height: 4), Text('${cmp['note']}', style: ts(13, FontWeight.w400, Tok.sub))],
          ],
          if (summary != null) ...[
            const SizedBox(height: 8),
            if ('${summary['text'] ?? ''}'.isNotEmpty) Text('${summary['text']}', style: ts(13, FontWeight.w400)),
            if (summary['price'] != null) const SizedBox(height: 6),
            if (summary['price'] != null) Text('${summary['price']}', style: ts(13, FontWeight.w600)),
          ],
          if (noPrice > 0) ...[
            const SizedBox(height: 4),
            Text('$noPrice pesaing tanpa harga terverifikasi tidak dihitung dalam perbandingan harga.', style: ts(13, FontWeight.w400, Tok.sub)),
          ],
        ]),
      ),
      const SizedBox(height: Tok.s16),
      Semantics(header: true, child: Text('Pembanding (${offers.length})', style: ts(16, FontWeight.w700))),
      const SizedBox(height: Tok.s8),
      if (offers.isEmpty)
        Notice('Belum ada pembanding yang sah. Tidak ada pembanding yang diisi sendiri; tambahkan sumber lewat uji pribadi atau coba lagi.', error: false),
      TwoUp(children: [for (final o in offers) _OfferCard(o)]),
      if (limits != null && '$limits'.trim().isNotEmpty) ...[
        const SizedBox(height: Tok.s8),
        Text('Keterbatasan', style: ts(12, FontWeight.w600, Tok.sub)),
        Text('$limits', style: ts(13, FontWeight.w400)),
      ],
    ];
  }
}

class _Header extends StatelessWidget {
  const _Header({required this.ctl, required this.name, required this.latest});
  final AnalysisCtl ctl;
  final String name;
  final bool latest;
  @override
  Widget build(BuildContext context) {
    if (ctl.loadError != null || !ctl.loaded) return const SizedBox.shrink(); // the loading/failed card carries its own Kiki: one mascot per screen
    final empty = ctl.comps?['research_status'] == 'none_verified';
    final failedResearch = ctl.comps?['research_failed'] == true || const {'search_failed', 'fetch_failed', 'extract_failed', 'failed'}.contains(ctl.comps?['research_status']);
    final text = failedResearch && !ctl.running ? 'Riset pesaing belum berhasil. Tidak ada hasil yang dikarang; coba lagi di bawah.' : empty && !ctl.running ? 'Belum ada pembanding yang bisa diverifikasi. Tidak ada yang kami karang; perluas area atau perjelas profil.' : switch (ctl.mascot) {
      'thinking' => 'Sedang menganalisis $name. Langkah yang sudah selesai muncul di bawah.',
      'success' => 'Hasil siap. Periksa pembanding dan tanggapan persona.',
      'needsEvidence' => ctl.notConfigured ? 'Analisis belum bisa berjalan.' : 'Bukti pembanding masih kurang. Hasil di bawah apa adanya.',
      _ => ctl.loaded && ctl.run == null ? 'Versi ini belum dianalisis, jadi belum ada pesaing atau persona untuk dibaca.' : latest ? 'Bandingkan $name dengan pesaing.' : (ctl.run == null ? 'Versi ini belum pernah dianalisis.' : 'Hasil versi lama untuk $name.'),
    };
    // running = magnifier, empty result = confused, finished = jumping; otherwise Kiki sits (no layout shift: the box is fixed)
    final blank = ctl.loaded && ctl.run == null; // nothing to read yet: confused pose, same as an empty result
    // magnifier only while the run is really queued/running; found = points once at the results; empty = confused; failed = sad
    final st = ctl.running
        ? MascotState.thinking
        : (ctl.status == 'gagal' || failedResearch)
            ? MascotState.error
            : (empty || blank)
                ? MascotState.needsEvidence
                : ctl.mascot == 'success'
                    ? MascotState.pointing
                    : mascotOf(ctl);
    return KikiNote(state: st, pose: 'duduk', text: text);
  }
}

class _Steps extends StatelessWidget {
  const _Steps({required this.ctl});
  final AnalysisCtl ctl;
  @override
  Widget build(BuildContext context) {
    final run = ctl.run!;
    final steps = [for (final s in (run['steps'] as List)) s as Map];
    var pi = 0;
    return SoftCard(
      padding: const EdgeInsets.all(14),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text('${run['completed_steps']} dari ${run['total_steps']} langkah selesai', style: ts(13, FontWeight.w600)),
        const SizedBox(height: 8),
        StepBar(done: (run['completed_steps'] as num).toInt(), total: (run['total_steps'] as num).toInt()),
        // a clean finish needs no checklist; it would push the results below the fold
        if (ctl.status != 'selesai') const SizedBox(height: 6),
        if (ctl.status != 'selesai') for (final s in steps) ...[
          Builder(builder: (_) {
            final st = s['step'] as String;
            if (st.startsWith('persona:')) pi++;
            final ok = s['status'] == 'selesai';
            return Padding(
              padding: const EdgeInsets.symmetric(vertical: 2),
              child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Icon(ok ? Icons.check_circle_outline : Icons.error_outline, size: 18, color: ok ? Tok.ink : Tok.error),
                const SizedBox(width: 8),
                Expanded(
                  child: Text('${stepLabel(st, pi)}${ok ? '' : ' gagal'}${!ok && s['detail'] != null ? ': ${s['detail']}' : ''}',
                      style: ts(13, FontWeight.w400, ok ? Tok.ink : Tok.error)),
                ),
              ]),
            );
          }),
        ],
        if (ctl.running)
          Padding(
            padding: const EdgeInsets.only(top: 4),
            child: Row(children: [
              const SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2)),
              const SizedBox(width: 10),
              Expanded(child: Text('Langkah berikutnya sedang dikerjakan', style: ts(13, FontWeight.w400, Tok.sub))),
            ]),
          ),
      ]),
    );
  }
}

class _OfferCard extends StatefulWidget {
  const _OfferCard(this.o);
  final Json o;
  @override
  State<_OfferCard> createState() => _OfferCardState();
}

class _OfferCardState extends State<_OfferCard> {
  bool _showRemoved = false;

  Future<void> _open(String url) async {
    final u = Uri.tryParse(url);
    if (u == null || !(u.scheme == 'https' || u.scheme == 'http')) return;
    await launchUrl(u, mode: LaunchMode.externalApplication); // external tab, never inside the app
  }

  @override
  Widget build(BuildContext context) {
    final o = widget.o;
    final included = o['included'] == true;
    final size = o['size'];
    final accessed = '${o['checked_at'] ?? o['accessed_at'] ?? ''}'.split('T').first;
    final biz = '${o['business_name'] ?? o['name']}';
    final isNew = o['business_name'] != null;
    final claims = [for (final c in (o['claims'] as List? ?? const [])) c as Map];
    final shown = claims.where((c) => c['status'] == 'didukung').toList();
    final removed = claims.where((c) => c['status'] == 'dihapus').toList();
    final demo = o['origin'] == 'Data Demo';
    final urls = [for (final u in (o['urls'] as List? ?? [o['url']])) if (u != null) '$u'];
    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
          color: included ? Tok.white : Tok.group,
          border: Border.all(color: included ? Tok.divider : Tok.line),
          borderRadius: BorderRadius.circular(Tok.rCard),
          boxShadow: included ? [BoxShadow(color: Tok.brown900.withValues(alpha: .05), blurRadius: 16, offset: const Offset(0, 6))] : null),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Expanded(child: Semantics(header: true, child: Text(biz, style: ts(14, FontWeight.w700)))),
          const SizedBox(width: 8),
          OriginLabel(o['origin'] as String?),
        ]),
        if (isNew) ...[
          const SizedBox(height: 2),
          if ('${o['product_name'] ?? ''}'.isNotEmpty) ...[Text('${o['product_name']}', style: ts(13, FontWeight.w500)), const SizedBox(height: 6)] else const SizedBox(height: 4),
          Pill(o['scope_label'] != null ? '${o['scope_label']}' : (o['kind'] == 'pengganti' ? 'Pengganti' : 'Langsung'),
              dark: (o['scope'] ?? o['kind']) == 'langsung'),
          if (o['relevance_reason'] != null) ...[
            const SizedBox(height: 6),
            Text('Mengapa relevan bagi pembeli: ${o['relevance_reason']}', style: ts(13, FontWeight.w400)),
          ],
        ],
        const SizedBox(height: 4),
        VerificationNote(o['verification_label'] as String?),
        const SizedBox(height: 8),
        Text(o['origin_price'] == null ? '${o['price_label'] ?? 'Harga belum tersedia'}' : 'Harga asal ${rupiah('${o['origin_price']}')} · ${size == null ? 'ukuran tidak tertulis' : '${_trim('$size')} ${o['unit'] ?? ''}'}',
            style: ts(13, FontWeight.w500)),
        if (included && o['normalized_price'] != null)
          Text('Sepadan: ${rupiah('${o['normalized_price']}')} per ${o['normalized_unit']}', style: ts(13, FontWeight.w600))
        else
          Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
            const Icon(Icons.block, size: 16, color: Tok.sub),
            const SizedBox(width: 6),
            Expanded(child: Text('Tidak dibandingkan: ${o['exclusion_reason'] ?? 'tidak sepadan'}', style: ts(13, FontWeight.w600))),
          ]),
        if (o['note'] != null && '${o['note']}'.isNotEmpty)
          Padding(padding: const EdgeInsets.only(top: 4), child: Text('${o['note']}', style: ts(13, FontWeight.w400, Tok.sub))),
        if (o['benefit'] != null) Padding(padding: const EdgeInsets.only(top: 4), child: Text('Manfaat: ${o['benefit']}', style: ts(13, FontWeight.w400, Tok.sub))),
        for (final c in shown) ...[
          const SizedBox(height: 6),
          Text('${c['field'] ?? 'Klaim'}: ${c['text']}', style: ts(13, FontWeight.w600)),
          if ('${c['quote'] ?? ''}'.isNotEmpty) Text('\u201C${c['quote']}\u201D', style: ts(12, FontWeight.w400, Tok.sub)),
        ],
        if (removed.isNotEmpty) ...[
          TextButton(
            style: const ButtonStyle(minimumSize: WidgetStatePropertyAll(Size(48, 48)), padding: WidgetStatePropertyAll(EdgeInsets.only(right: 12)), alignment: Alignment.centerLeft, foregroundColor: WidgetStatePropertyAll(Tok.sub)),
            onPressed: () => setState(() => _showRemoved = !_showRemoved),
            child: Text('${removed.length} klaim dihapus Critic', style: ts(12, FontWeight.w600, Tok.sub).copyWith(decoration: TextDecoration.underline)),
          ),
          if (_showRemoved)
            for (final c in removed)
              Padding(
                padding: const EdgeInsets.only(bottom: 4),
                child: Text('Tidak dipakai sebagai fakta: ${c['reason'] ?? 'bukti tidak cukup'}', style: ts(12, FontWeight.w400, Tok.sub)),
              ),
        ],
        if (accessed.isNotEmpty) Text('Diperiksa $accessed', style: ts(11, FontWeight.w400, Tok.sub)),
        Wrap(spacing: 8, children: [
          isNew ? RefLink(type: 'pesaing', id: '${o['evidence_id']}') : EvidenceLink(evidenceId: '${o['evidence_id']}'),
          if (!demo)
            for (var i = 0; i < urls.length; i++)
              Semantics(
                button: true,
                label: 'Buka sumber $biz${urls.length > 1 ? ' ${i + 1}' : ''}',
                excludeSemantics: true,
                child: TextButton.icon(
                  style: ButtonStyle(
                    minimumSize: const WidgetStatePropertyAll(Size(48, 48)),
                    padding: const WidgetStatePropertyAll(EdgeInsets.only(right: 12)),
                    foregroundColor: const WidgetStatePropertyAll(Tok.ink),
                    side: WidgetStateProperty.resolveWith((s) => s.contains(WidgetState.focused) ? const BorderSide(color: Tok.focus, width: 2) : null),
                  ),
                  icon: const Icon(Icons.open_in_new, size: 18),
                  label: Text('Buka sumber', style: ts(13, FontWeight.w600).copyWith(decoration: TextDecoration.underline)),
                  onPressed: () => _open(urls[i]),
                ),
              ),
        ]),
        if (demo) Text('Tautan contoh Data Demo: bukan sumber nyata, tidak dibuka.', style: ts(12, FontWeight.w400, Tok.sub)),
      ]),
    );
  }
}

/// "1.0000" -> "1", "2.50" -> "2,5"
String _trim(String n) => n.contains('.') ? n.replaceFirst(RegExp(r'\.?0+$'), '').replaceAll('.', ',') : n;
