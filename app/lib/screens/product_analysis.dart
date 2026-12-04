import 'package:material_ui/material_ui.dart';

import '../core/analysis.dart';
import '../core/app_state.dart';
import '../core/models.dart';
import '../core/review.dart';
import '../core/theme.dart';
import '../ui/labels.dart';
import '../ui/mascot.dart';
import '../ui/widgets.dart';
import 'analysis.dart';
import 'reactions.dart';
import 'readiness.dart';

/// "Analisis Produk": one summary of the SELECTED version (competitor research, persona reactions, readiness), each with
/// its own status and the way into the full screen. Opening it only reads: an analysis starts only from the button here.
class ProductAnalysisScreen extends StatelessWidget {
  const ProductAnalysisScreen({super.key, required this.productId});
  final String productId;
  @override
  Widget build(BuildContext context) => ScreenFrame(
        title: 'Analisis Produk',
        subtitle: 'Riset pesaing, tanggapan persona, kesiapan',
        maxWidth: 720,
        child: AnalysisHost(
          productId: productId,
          empty: const NoProduct(what: 'Analisis butuh produk.'),
          builder: (c, p, ctl) => _Summary(product: p, ctl: ctl),
        ),
      );
}

class _Summary extends StatefulWidget {
  const _Summary({required this.product, required this.ctl});
  final Product product;
  final AnalysisCtl ctl;
  @override
  State<_Summary> createState() => _SummaryState();
}

class _SummaryState extends State<_Summary> {
  ReviewCtl? _rc;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AppScope.read(context);
    final rc = app.reviewFor(widget.product);
    if (!identical(rc, _rc)) {
      _rc?.removeListener(_changed);
      _rc = rc..addListener(_changed);
      if (!rc.loaded) WidgetsBinding.instance.addPostFrameCallback((_) => rc.load()); // GET only
    }
  }

  void _changed() {
    if (mounted) setState(() {});
  }

  @override
  void dispose() {
    _rc?.removeListener(_changed);
    super.dispose();
  }

  void _go(Widget s) => Navigator.of(context).push(MaterialPageRoute(builder: (_) => s));

  @override
  Widget build(BuildContext context) {
    final ctl = widget.ctl, p = widget.product;
    final no = AppScope.of(context).versionNoFor(p);
    final name = ctl.version?.name ?? p.latest.name;
    final rc = _rc!;
    // one run action at most: first test, progress, or retest of changed content; with a current result there is none
    Widget? run;
    String? statusText;
    if (!ctl.loaded) {
      statusText = null;
    } else if (ctl.run == null) {
      statusText = 'Versi $no ($name) belum diuji. Belum ada riset pesaing atau tanggapan persona untuk isinya.';
      run = PrimaryButton('Jalankan analisis', onPressed: () => _go(CompetitorScreen(productId: p.id, autoStart: true)));
    } else if (ctl.running) {
      statusText = 'Analisis versi $no sedang berjalan.';
      run = PrimaryButton('Lihat progres analisis', onPressed: () => _go(CompetitorScreen(productId: p.id)));
    } else if (ctl.needsRetest) {
      statusText = 'Perlu diuji ulang. ${ctl.retestReason} Hasil di bawah dibuat untuk isi lama.';
      run = PrimaryButton('Uji ulang', onPressed: () => _go(CompetitorScreen(productId: p.id, autoStart: true)));
    }
    final hasResult = ctl.loaded && ctl.run != null;
    Widget section(String title, String body, String label, Widget target, {bool primary = false, List<Widget> tags = const []}) => SoftCard(
          margin: const EdgeInsets.only(bottom: Tok.s12),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Row(children: [Expanded(child: Semantics(header: true, child: Text(title, style: ts(16, FontWeight.w700)))), ...tags]),
            const SizedBox(height: 4),
            Text(body, style: ts(14, FontWeight.w400)),
            const SizedBox(height: Tok.s12),
            primary ? PrimaryButton(label, onPressed: () => _go(target)) : SecondaryButton(label, onPressed: () => _go(target)),
          ]),
        );
    final nextIsReadiness = run == null && hasResult;
    return ListView(padding: const EdgeInsets.fromLTRB(Tok.s20, Tok.s16, Tok.s20, Tok.s24), children: [
      if (ctl.loaded && ctl.run != null) KikiNote(state: ctl.running ? MascotState.thinking : ctl.status == 'gagal' ? MascotState.error : MascotState.idle, pose: 'duduk', text: ctl.running ? 'Analisis sedang berjalan. Hasil muncul per langkah.' : 'Tiga hasil untuk versi $no: pesaing, persona, dan kesiapan.'),
      if (ctl.loaded && ctl.run != null) const SizedBox(height: Tok.s16),
      if (ctl.loaded && ctl.run == null) ...[const KikiNote(state: MascotState.needsEvidence, pose: 'bingung', text: 'Versi ini belum punya hasil. Jalankan analisis untuk mulai.'), const SizedBox(height: Tok.s16)],
      if (ctl.loadError != null) ...[Notice(ctl.loadError!, action: ctl.load, actionLabel: 'Muat ulang'), const SizedBox(height: Tok.s12)],
      if (!ctl.loaded && ctl.loadError == null) const Center(child: Padding(padding: EdgeInsets.all(24), child: CircularProgressIndicator())),
      if (statusText != null) ...[Notice(statusText, error: false), const SizedBox(height: Tok.s12)],
      if (run != null) ...[run, const SizedBox(height: Tok.s16)],
      if (ctl.loaded) ...[
        section('Riset pesaing', _compText(ctl), 'Lihat riset pesaing', CompetitorScreen(productId: p.id)),
        section('Tanggapan persona', _reactText(ctl), 'Lihat tanggapan persona', ReactionsScreen(productId: p.id), tags: const [OriginLabel('Simulasi AI')]),
        section('Rekomendasi kesiapan', _readyText(rc), 'Lihat rekomendasi kesiapan', ReadinessScreen(productId: p.id), primary: nextIsReadiness),
      ],
    ]);
  }

  String _compText(AnalysisCtl c) {
    final comps = c.comps;
    if (c.run == null || comps == null) return 'Belum ada hasil riset pesaing untuk versi ini.';
    final rs = comps['research_status'];
    if (rs == 'none_verified') return '${comps['research_message'] ?? 'Belum menemukan pesaing yang dapat diverifikasi.'}';
    if (const {'search_failed', 'fetch_failed', 'extract_failed'}.contains(rs)) return '${comps['research_message'] ?? 'Riset pesaing gagal.'}';
    return '${c.offers.length} pembanding dari sumber yang dapat dibuka.';
  }

  String _reactText(AnalysisCtl c) {
    final r = c.reacts;
    if (c.run == null || r == null) return 'Belum ada tanggapan persona untuk versi ini.';
    final k = r['counts'] as Map;
    final done = (k['Tertarik'] as num).toInt() + (k['Ragu'] as num).toInt() + (k['Menolak'] as num).toInt();
    if (done == 0) return 'Belum ada persona yang menanggapi.';
    return '$done persona menanggapi: ${k['Tertarik']} Tertarik · ${k['Ragu']} Ragu · ${k['Menolak']} Menolak.';
  }

  String _readyText(ReviewCtl rc) {
    if (rc.readiness == null) return rc.loadError ?? (rc.loaded ? 'Status kesiapan belum tersedia untuk versi ini.' : 'Memuat status kesiapan...');
    final rec = rc.published == null ? 'Rekomendasi belum disusun.' : 'Rekomendasi sudah terbit.';
    return 'Status saat ini: ${rc.status}. $rec';
  }
}
