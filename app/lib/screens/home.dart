import 'package:material_ui/material_ui.dart';

import '../core/analysis.dart';
import '../core/api.dart';
import '../core/app_state.dart';
import '../core/models.dart';
import '../core/theme.dart';
import '../ui/evidence.dart';
import '../ui/mascot.dart';
import '../ui/widgets.dart';
import '../ui/labels.dart';
import 'account.dart';
import 'analysis.dart';
import 'chat.dart';
import 'compare.dart';
import 'daily.dart';
import 'placeholders.dart';
import 'delete.dart';
import 'product_analysis.dart';
import 'profile.dart';
import 'reviews.dart';
import 'stage.dart';

const _tabs = [
  (Icons.home_outlined, Icons.home, 'Beranda'),
  (Icons.science_outlined, Icons.science, 'Uji Produk'),
  (Icons.insights_outlined, Icons.insights, 'Pasca Rilis'),
  (Icons.chat_bubble_outline, Icons.chat_bubble, 'Chat'),
];

/// Signed-in shell: bottom nav on phones, rail + product context panel on wide screens.
class Shell extends StatefulWidget {
  const Shell({super.key});
  @override
  State<Shell> createState() => _ShellState();
}

class _ShellState extends State<Shell> {
  int _tab = 0;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AppScope.read(context);
    app.openAction = (a) => openDailyAction(app, a); // a notification opens the product and tab of its action
  }

  Widget _content(AppState app) => switch (_tab) {
        0 => const HomeTab(),
        1 => const _TabPage(title: 'Uji Produk', subtitle: 'Langkah 2 dari 4 · Market Research Agent', child: CompetitorBody()),
        2 => const PostReleaseBody(),
        _ => const _TabPage(title: 'Chat', child: ChatBody()),
      };

  @override
  Widget build(BuildContext context) {
    final app = AppScope.of(context);
    final wide = MediaQuery.sizeOf(context).width >= Tok.phoneBreakpoint;
    final body = KeyedSubtree(key: ValueKey(_tab), child: _content(app));
    return PopScope(
      canPop: _tab == 0,
      onPopInvokedWithResult: (didPop, _) {
        if (!didPop) setState(() => _tab = 0); // Android back: other tab -> Beranda, then exit
      },
      child: Scaffold(
        body: SafeArea(
          child: wide
              ? Row(children: [
                  NavigationRail(
                    selectedIndex: _tab,
                    onDestinationSelected: (i) => setState(() => _tab = i),
                    labelType: NavigationRailLabelType.all,
                    backgroundColor: Tok.white,
                    indicatorColor: Tok.lavender,
                    leading: Padding(padding: const EdgeInsets.symmetric(vertical: 12), child: Text('SIDEKICK', style: ts(13, FontWeight.w700))),
                    destinations: [for (final t in _tabs) NavigationRailDestination(icon: Icon(t.$1), selectedIcon: Icon(t.$2), label: Text(t.$3))],
                  ),
                  const VerticalDivider(width: 1),
                  Expanded(child: Center(child: ConstrainedBox(constraints: const BoxConstraints(maxWidth: 1040), child: body))),
                  const VerticalDivider(width: 1),
                  SizedBox(width: 280, child: ContextPanel(app: app)),
                ])
              : body,
        ),
        bottomNavigationBar: wide
            ? null
            : NavigationBar(
                selectedIndex: _tab,
                onDestinationSelected: (i) => setState(() => _tab = i),
                backgroundColor: Tok.white,
                indicatorColor: Tok.lavender,
                destinations: [for (final t in _tabs) NavigationDestination(icon: Icon(t.$1), selectedIcon: Icon(t.$2), label: t.$3)],
              ),
      ),
    );
  }
}

class ContextPanel extends StatelessWidget {
  const ContextPanel({super.key, required this.app});
  final AppState app;
  @override
  Widget build(BuildContext context) {
    final p = app.activeProduct;
    final no = p == null ? 0 : app.versionNoFor(p);
    // the version being viewed, not the latest: an older one is named from its own (already loaded) analysis controller
    final viewing = p == null || no == p.latest.versionNo ? null : app.analysisFor(p, no);
    return viewing == null ? _panel(p, no, null) : ListenableBuilder(listenable: viewing, builder: (context, _) => _panel(p, no, viewing.version));
  }

  Widget _panel(Product? p, int no, ProductVersion? ver) {
    final v = ver ?? (p != null && no == p.latest.versionNo ? p.latest : null);
    return Container(
      color: Tok.chatBg,
      padding: const EdgeInsets.all(Tok.s20),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text('Konteks aktif', style: ts(12, FontWeight.w600, Tok.sub)),
        const SizedBox(height: 12),
        Text('Usaha', style: ts(12, FontWeight.w400, Tok.sub)),
        Text(app.business?.name ?? '-', style: ts(15, FontWeight.w700)),
        if (app.businesses.length > 1) BusinessSwitcher(app: app),
        const SizedBox(height: 16),
        Text('Produk', style: ts(12, FontWeight.w400, Tok.sub)),
        if (p == null) Text('Belum ada produk', style: ts(14, FontWeight.w500, Tok.sub))
        else ...[
          Text(v?.name ?? 'Versi $no', style: ts(15, FontWeight.w700)),
          const SizedBox(height: 4),
          Wrap(spacing: 6, runSpacing: 4, children: [Pill('v$no'), if (v != null) ...[Pill(v.stage), Pill(v.industry)]]),
        ],
        if (app.business?.isDemo ?? false) ...[const SizedBox(height: 12), const OriginLabel('Data Demo')],
        const Spacer(),
        Text(app.email ?? '', style: ts(12, FontWeight.w400, Tok.sub)),
      ]),
    );
  }
}

String _greetName(AppState a) => (a.ownerName ?? '').trim().split(RegExp(r'\s+')).first;

/// 03.1 Beranda.
class HomeTab extends StatelessWidget {
  const HomeTab({super.key});

  @override
  Widget build(BuildContext context) {
    final app = AppScope.of(context);
    final b = app.business;
    void add() => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const StageScreen()));
    // Evidence of a daily action opens beside the summary on wide screens and in a bottom sheet on phones.
    return EvidenceScope(
      child: Backdrop(top: Tok.bgGreenTop, bottom: Tok.bgGreenBottom, child: Center(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 720),
          child: ListView(padding: const EdgeInsets.fromLTRB(Tok.s20, Tok.s12, Tok.s20, Tok.s24), children: [
            Row(children: [
              Expanded(
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Wrap(spacing: 8, crossAxisAlignment: WrapCrossAlignment.center, children: [
                    Text(b?.name ?? '', key: const Key('home-business'), style: ts(12, FontWeight.w400, Tok.sub)),
                    if (b?.isDemo ?? false) const OriginLabel('Data Demo'),
                  ]),
                  Text('SIDEKICK', style: ts(20, FontWeight.w700)),
                ]),
              ),
              if (app.businesses.length > 1) BusinessSwitcher(app: app),
              IconButton(
                tooltip: app.notificationsEnabled ? 'Matikan pengingat Ringkasan Harian' : 'Nyalakan pengingat Ringkasan Harian',
                icon: Icon(app.notificationsEnabled ? Icons.notifications_active : Icons.notifications_none, size: 26),
                style: const ButtonStyle(minimumSize: WidgetStatePropertyAll(Size(48, 48))),
                onPressed: () async {
                  final msg = await app.setNotifications(!app.notificationsEnabled);
                  if (msg != null && context.mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(msg)));
                },
              ),
              PopupMenuButton<String>(
                tooltip: 'Akun',
                icon: const Icon(Icons.account_circle_outlined, size: 28),
                onSelected: (v) => v == 'plan' ? Navigator.of(context).push(MaterialPageRoute<void>(builder: (_) => const AccountScreen())) : app.logout(),
                itemBuilder: (_) => [
                  PopupMenuItem(enabled: false, child: Text(app.email ?? '', style: ts(13, FontWeight.w400, Tok.sub))),
                  PopupMenuItem(value: 'plan', child: Text('Paket ${app.business?.planLabel ?? 'Gratis'} dan izin')),
                  const PopupMenuItem(value: 'out', child: Text('Keluar')),
                ],
              ),
            ]),
            const SizedBox(height: Tok.s16),
            if (app.productsFailed) ...[
              Notice('Daftar produk belum dapat dimuat. Periksa koneksi ke server.', action: () => app.refreshProducts(silent: true), actionLabel: 'Muat ulang'),
              const SizedBox(height: Tok.s12),
            ],
            if (app.products.isEmpty && !app.productsFailed)
              SoftCard(
                tint: true,
                padding: const EdgeInsets.all(Tok.s20),
                child: Column(children: [
                  const Mascot(size: 110, greet: true, idlePose: 'bingung'),
                  const SizedBox(height: Tok.s12),
                  Semantics(header: true, child: Text('Halo, ${_greetName(app)}!', style: ts(17, FontWeight.w700))),
                  const SizedBox(height: 4),
                  Text('Usahamu belum punya produk. Tambahkan produk pertama untuk mulai menguji.', textAlign: TextAlign.center, style: ts(14, FontWeight.w400)),
                  const SizedBox(height: Tok.s16),
                  PrimaryButton('Tambah produk', onPressed: add),
                ]),
              )
            else if (app.products.isNotEmpty) ...[
              const DailySummaryCard(),
              const SizedBox(height: Tok.s24),
              Text('Produk Saya', style: ts(17, FontWeight.w700)),
              const SizedBox(height: Tok.s12),
              for (final p in app.products) Padding(padding: const EdgeInsets.only(bottom: 10), child: _ProductTile(p)),
              const SizedBox(height: 6),
              if (b?.quotaFull ?? false)
                Text('Paket Gratis dibatasi ${b!.productLimit} produk. Tingkatkan paket untuk menambah produk.', style: ts(13, FontWeight.w400, Tok.sub))
              else
                SecondaryButton('+ Tambah Produk', onPressed: add),
            ],
          ]),
        ),
      )),
    );
  }
}

class _ProductTile extends StatelessWidget {
  const _ProductTile(this.p);
  final Product p;
  @override
  Widget build(BuildContext context) {
    final v = p.latest;
    return Semantics(
      button: true,
      child: Material(
        color: Tok.white,
        elevation: 0,
        shadowColor: Tok.brown900,
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(Tok.rCard), side: const BorderSide(color: Tok.divider)),
        child: InkWell(
          borderRadius: BorderRadius.circular(Tok.rCard),
          focusColor: Tok.focus.withValues(alpha: .15),
          onTap: () {
            AppScope.read(context).selectProduct(p.id);
            Navigator.of(context).push(MaterialPageRoute(builder: (_) => ProductDetailScreen(productId: p.id)));
          },
          child: Padding(
            padding: const EdgeInsets.all(14),
            child: Row(children: [
              Container(width: 44, height: 44, decoration: BoxDecoration(color: Tok.mint, borderRadius: BorderRadius.circular(Tok.rButton)), child: const Icon(Icons.inventory_2_outlined, color: Tok.greenText)),
              const SizedBox(width: 12),
              Expanded(
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Text(v.name, style: ts(14, FontWeight.w600)),
                  Text('${priceWithUnit(v.price, v.unit)} · ${v.industry}', style: ts(12, FontWeight.w400, Tok.sub)),
                  const SizedBox(height: 6),
                  Wrap(spacing: 8, runSpacing: 4, crossAxisAlignment: WrapCrossAlignment.center, children: [Pill(v.stage, dark: v.stage == stageSold), Text('Versi ${v.versionNo}', style: ts(12, FontWeight.w500, Tok.sub))]),
                ]),
              ),
              PopupMenuButton<String>(
                tooltip: 'Tindakan produk ${v.name}',
                icon: const Icon(Icons.more_vert),
                style: const ButtonStyle(minimumSize: WidgetStatePropertyAll(Size(48, 48))),
                onSelected: (_) => deleteProductFlow(context, p),
                itemBuilder: (_) => [PopupMenuItem(value: 'del', child: Text('Hapus produk', style: ts(14, FontWeight.w500, Tok.error)))],
              ),
            ]),
          ),
        ),
      ),
    );
  }
}

/// Title row for product-bound tabs; the body shows the business/product/version bar itself.
class _TabPage extends StatelessWidget {
  const _TabPage({required this.title, this.subtitle, required this.child});
  final String title;
  final String? subtitle;
  final Widget child;
  @override
  Widget build(BuildContext context) => Column(children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(Tok.s20, Tok.s16, Tok.s20, Tok.s8),
          child: Align(
            alignment: Alignment.centerLeft,
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Semantics(header: true, child: Text(title, style: ts(17, FontWeight.w700))),
              if (subtitle != null) Text(subtitle!, style: ts(12, FontWeight.w400, Tok.sub)),
            ]),
          ),
        ),
        const Divider(height: 1),
        Expanded(child: child),
      ]);
}

/// Product detail: any saved version can be opened; revising the latest creates the next version.
class ProductDetailScreen extends StatefulWidget {
  const ProductDetailScreen({super.key, required this.productId});
  final String productId;
  @override
  State<ProductDetailScreen> createState() => _ProductDetailScreenState();
}

class _ProductDetailScreenState extends State<ProductDetailScreen> {
  List<ProductVersion> _versions = [];
  bool _failed = false;
  AnalysisCtl? _ctl; // results of the SELECTED version; swapped when the version changes or the product is invalidated

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (_versions.isEmpty && !_failed) _load();
  }

  @override
  void dispose() {
    _ctl?.detach();
    super.dispose();
  }

  Future<void> _load() async {
    final app = AppScope.read(context);
    setState(() => _failed = false);
    try {
      final j = await app.api.get('/businesses/${app.business!.id}/products/${widget.productId}/versions');
      if (!mounted) return;
      setState(() => _versions = [for (final v in j['versions'] as List) ProductVersion.fromJson(v)]);
    } on NetworkFailure {
      if (mounted) setState(() => _failed = true);
    } on ApiException {
      if (mounted) setState(() => _failed = true);
    }
  }

  Future<void> _open(Widget screen) async {
    await Navigator.of(context).push(MaterialPageRoute(builder: (_) => screen));
    if (mounted) _load(); // what was edited, revised or deleted over there shows here at once
  }

  Future<void> _deleteVersion(Product prod, int no) async {
    if (await deleteVersionFlow(context, prod, no) && mounted) {
      final gone = AppScope.read(context).products.every((x) => x.id != prod.id);
      if (gone) {
        Navigator.of(context).popUntil((r) => r.isFirst); // the last-version path removed the whole product
      } else {
        _load();
      }
    }
  }

  Future<void> _deleteProduct(Product prod) async {
    if (await deleteProductFlow(context, prod) && mounted) Navigator.of(context).popUntil((r) => r.isFirst);
  }

  @override
  Widget build(BuildContext context) {
    final app = AppScope.of(context);
    Product? p;
    for (final x in app.products) {
      if (x.id == widget.productId) p = x;
    }
    if (p == null) return const NotBuilt(title: 'Produk', message: 'Produk tidak ditemukan. Mungkin sudah dihapus.');
    final prod = p;
    if (_versions.isNotEmpty && !_sameNumbers(prod)) {
      WidgetsBinding.instance.addPostFrameCallback((_) => mounted ? _load() : null);
    }
    final no = app.versionNoFor(prod);
    final v = _versions.isEmpty ? null : _versions.firstWhere((e) => e.versionNo == no, orElse: () => _versions.last);
    final latest = v != null && v.versionNo == prod.latest.versionNo;
    final ctl = v == null ? null : app.analysisFor(prod, v.versionNo);
    if (!identical(ctl, _ctl)) {
      _ctl?.detach();
      _ctl = ctl;
      if (ctl != null) WidgetsBinding.instance.addPostFrameCallback((_) => ctl.attach());
    }
    return ScreenFrame(
      title: prod.latest.name,
      subtitle: '${app.business?.name} · versi terbaru ${prod.latest.versionNo}',
      actions: [
        PopupMenuButton<String>(
          tooltip: 'Tindakan produk',
          icon: const Icon(Icons.more_vert),
          style: const ButtonStyle(minimumSize: WidgetStatePropertyAll(Size(48, 48))),
          onSelected: (a) => a == 'version' ? _deleteVersion(prod, no) : _deleteProduct(prod),
          itemBuilder: (_) => [
            PopupMenuItem(value: 'version', child: Text('Hapus versi ini', style: ts(14, FontWeight.w500, Tok.error))),
            PopupMenuItem(value: 'product', child: Text('Hapus produk', style: ts(14, FontWeight.w500, Tok.error))),
          ],
        ),
      ],
      child: ListView(padding: const EdgeInsets.all(Tok.s20), children: [
        if (_failed) Notice('Versi produk belum dapat dimuat.', action: _load),
        if (v == null && !_failed) const Center(child: Padding(padding: EdgeInsets.all(24), child: CircularProgressIndicator())),
        if (v != null) ...[
          Wrap(spacing: 8, runSpacing: 8, children: [
            for (final x in _versions)
              ChoiceChip(
                label: Text('Versi ${x.versionNo}'),
                selected: x.versionNo == v.versionNo,
                onSelected: (_) => app.chooseVersion(prod.id, x.versionNo),
              ),
          ]),
          const SizedBox(height: Tok.s16),
          if (!latest) ...[Notice('Ini versi ${v.versionNo}, bukan yang terbaru. Edit mengubah versi ini; Revisi membuat versi baru darinya.', error: false), const SizedBox(height: Tok.s12)],
          if (ctl != null) ListenableBuilder(listenable: ctl, builder: (c, _) => _testActions(ctl, prod)),
          if (prod.versionCount > 1) ...[
            SecondaryButton('Bandingkan versi', onPressed: () => _open(CompareScreen(productId: prod.id))),
            const SizedBox(height: Tok.s8),
          ],
          SecondaryButton('Edit versi ini', onPressed: () => _open(ProfileScreen(stage: v.stage, product: prod, versionNo: v.versionNo, edit: true))),
          const SizedBox(height: Tok.s8),
          SecondaryButton('Revisi produk', onPressed: () => _open(ProfileScreen(stage: v.stage, product: prod, versionNo: v.versionNo))),
          const SizedBox(height: Tok.s20),
          SoftCard(child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          _row('Nama produk', v.name),
          _row('Deskripsi dan manfaat', v.description),
          _row('Sektor usaha', v.industry),
          _row('Harga', priceWithUnit(v.price, v.unit)),
          _row('Target pembeli', v.target),
          if ((v.region ?? '').isNotEmpty) _row('Wilayah pasar', v.region!),
          _row('Tahap', v.stage),
          if (v.variants.isNotEmpty) _row('Varian', v.variants.map((e) => e.name).join(', ')),
          ])),
        ],
      ]),
    );
  }

  bool _sameNumbers(Product prod) {
    final have = [for (final v in _versions) v.versionNo];
    return have.length == prod.versionNos.length && [for (var i = 0; i < have.length; i++) have[i] == prod.versionNos[i]].every((b) => b);
  }

  /// The one primary action of the detail: "Analisis Produk" opens the summary of the selected version (it only reads).
  /// A short status line says why the summary matters; running or re-running is offered inside the summary.
  Widget _testActions(AnalysisCtl ctl, Product prod) {
    if (!ctl.loaded) return ctl.loadError == null ? const SizedBox.shrink() : Padding(padding: const EdgeInsets.only(bottom: Tok.s12), child: Notice(ctl.loadError!, action: ctl.load, actionLabel: 'Muat ulang'));
    final note = ctl.run == null
        ? 'Versi ini belum diuji.'
        : ctl.running
            ? 'Analisis versi ini sedang berjalan.'
            : ctl.needsRetest
                ? 'Perlu diuji ulang. ${ctl.retestReason}'
                : null;
    return Padding(
      padding: const EdgeInsets.only(bottom: Tok.s8),
      child: Column(children: [
        if (note != null) ...[Notice(note, error: false), const SizedBox(height: Tok.s8)],
        PrimaryButton('Analisis Produk', onPressed: () => _open(ProductAnalysisScreen(productId: prod.id))),
      ]),
    );
  }

  Widget _row(String k, String v) => Padding(
        padding: const EdgeInsets.only(bottom: 12, top: 2),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(k, style: ts(12, FontWeight.w600, Tok.sub)),
          const SizedBox(height: 2),
          SelectableText(v, style: ts(15, FontWeight.w400)),
        ]),
      );
}
