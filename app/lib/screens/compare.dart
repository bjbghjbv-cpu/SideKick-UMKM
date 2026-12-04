import 'package:material_ui/material_ui.dart';

import '../core/analysis.dart';
import '../core/app_state.dart';
import '../core/models.dart';
import '../core/review.dart';
import '../core/theme.dart';
import '../ui/evidence.dart';
import '../ui/labels.dart';
import '../ui/widgets.dart';
import 'reactions.dart';

const _fieldLabels = {
  'name': 'Nama produk',
  'description': 'Deskripsi dan manfaat',
  'industry': 'Sektor usaha',
  'price': 'Harga',
  'currency': 'Mata uang',
  'unit': 'Satuan atau periode',
  'target': 'Target pembeli',
  'stage': 'Tahap',
};

/// "Bandingkan versi": persona reactions of two versions of one product, anchored by persona_id.
class CompareScreen extends StatelessWidget {
  const CompareScreen({super.key, required this.productId});
  final String productId;
  @override
  Widget build(BuildContext context) => ScreenFrame(
        title: 'Bandingkan Versi',
        subtitle: 'Persona yang sama, dua versi produk',
        maxWidth: 1040,
        child: _CompareBody(productId: productId),
      );
}

class _CompareBody extends StatefulWidget {
  const _CompareBody({required this.productId});
  final String productId;
  @override
  State<_CompareBody> createState() => _CompareBodyState();
}

class _CompareBodyState extends State<_CompareBody> {
  bool _kicked = false;

  @override
  Widget build(BuildContext context) {
    final app = AppScope.of(context);
    Product? p;
    for (final x in app.products) {
      if (x.id == widget.productId) p = x;
    }
    if (p == null) return const NoProduct(what: 'Perbandingan butuh produk.');
    final prod = p;
    final ctl = app.compareFor(prod);
    if (prod.versionCount < 2) {
      return ListView(padding: const EdgeInsets.all(Tok.s20), children: [
        ContextBar(product: prod, showVersions: false),
        const SizedBox(height: Tok.s16),
        const Notice('Produk ini baru punya satu versi. Revisi produk dulu untuk membandingkan dua versi.', error: false),
      ]);
    }
    if (!_kicked) {
      _kicked = true;
      final f = ctl.from ?? prod.versionNos[prod.versionNos.length - 2], t = ctl.to ?? prod.versionNos.last;
      WidgetsBinding.instance.addPostFrameCallback((_) => ctl.load(f, t, force: true));
    }
    return EvidenceScope(child: ListenableBuilder(listenable: ctl, builder: (c, _) => _View(product: prod, ctl: ctl)));
  }
}

class _View extends StatelessWidget {
  const _View({required this.product, required this.ctl});
  final Product product;
  final CompareCtl ctl;

  Widget _picker(String label, int? sel, ValueChanged<int> on) => Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text(label, style: ts(12, FontWeight.w600, Tok.sub)),
        const SizedBox(height: 4),
        Wrap(spacing: 6, runSpacing: 6, children: [
          for (final i in product.versionNos) ChoiceChip(key: Key('$label-$i'), label: Text('Versi $i'), selected: sel == i, onSelected: (_) => on(i)),
        ]),
      ]);

  @override
  Widget build(BuildContext context) {
    final f = ctl.from ?? product.versionNos.first, t = ctl.to ?? product.versionNos.last;
    final d = ctl.data;
    final same = f == t;
    final children = <Widget>[
      _picker('Versi lama', f, (i) => ctl.load(i, t)),
      const SizedBox(height: Tok.s12),
      _picker('Versi baru', t, (i) => ctl.load(f, i)),
      const SizedBox(height: Tok.s16),
      if (same) const Notice('Pilih dua versi yang berbeda.', error: false),
      if (ctl.error != null) Notice(ctl.error!, action: ctl.reload, actionLabel: 'Coba lagi'),
      if (ctl.loading) const Center(child: Padding(padding: EdgeInsets.all(24), child: CircularProgressIndicator())),
      if (d != null && !same && !ctl.loading) ..._content(context, d),
    ];
    return Column(children: [
      ContextBar(product: product, showVersions: false),
      Expanded(child: ListView(scrollCacheExtent: const ScrollCacheExtent.pixels(8000), padding: const EdgeInsets.fromLTRB(Tok.s20, Tok.s16, Tok.s20, Tok.s24), children: children)),
    ]);
  }

  List<Widget> _content(BuildContext context, Json d) {
    final diffs = [for (final x in (d['profile_differences'] as List)) x as Map];
    final items = [for (final x in (d['personas'] as List)) x as Json]..sort((a, b) => (a['position'] as num).compareTo(b['position'] as num));
    final s = d['summary'] as Map;
    final from = d['from_version'], to = d['to_version'];
    return [
      SoftCard(
        tint: true,
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Semantics(header: true, child: Text('Perbedaan profil versi $from ke versi $to', style: ts(15, FontWeight.w700))),
          const SizedBox(height: 6),
          if (diffs.isEmpty) Text('Profil kedua versi sama; perbedaan hanya datang dari tanggapan persona.', style: ts(13, FontWeight.w400, Tok.sub)),
          for (final x in diffs)
            Padding(
              padding: const EdgeInsets.only(bottom: 6),
              child: Wrap(crossAxisAlignment: WrapCrossAlignment.center, spacing: 6, children: [
                Text('${_fieldLabels[x['field']] ?? x['field']}:', style: ts(13, FontWeight.w600)),
                Text(_val(x['field'], x['old']), style: ts(13, FontWeight.w400, Tok.sub).copyWith(decoration: TextDecoration.lineThrough)),
                const Icon(Icons.arrow_forward, size: 14),
                Text(_val(x['field'], x['new']), style: ts(13, FontWeight.w600)),
              ]),
            ),
          const SizedBox(height: 4),
          Text('${s['changed']} persona berubah · ${s['unchanged_rejections']} penolakan belum berubah · ${s['missing']} tanpa tanggapan di salah satu sisi',
              key: const Key('cmp-summary'), style: ts(13, FontWeight.w600)),
          const SizedBox(height: 6),
          Wrap(spacing: 6, runSpacing: 4, children: [
            for (final o in {...(d['origins']['lama'] as List), ...(d['origins']['baru'] as List)}) OriginLabel(o as String?),
          ]),
        ]),
      ),
      const SizedBox(height: Tok.s16),
      Semantics(header: true, child: Text('Persona (${items.length})', style: ts(16, FontWeight.w700))),
      const SizedBox(height: Tok.s8),
      for (final it in items)
        Padding(
          padding: const EdgeInsets.only(bottom: 12),
          child: _PersonaCompare(key: ValueKey('cmp-${it['persona_id']}'), item: it, from: from as int, to: to as int, ctl: ctl),
        ),
    ];
  }

  String _val(Object? field, Object? v) => field == 'price' ? rupiah('$v') : '$v';
}

enum _Kind { changed, same, rejection, missing }

class _PersonaCompare extends StatelessWidget {
  const _PersonaCompare({super.key, required this.item, required this.from, required this.to, required this.ctl});
  final Json item;
  final int from, to;
  final CompareCtl ctl;

  _Kind get kind => item['missing'] != null
      ? _Kind.missing
      : item['changed'] == true
          ? _Kind.changed
          : item['unchanged_rejection'] == true
              ? _Kind.rejection
              : _Kind.same;

  @override
  Widget build(BuildContext context) {
    final prof = (item['profile'] as Map?) ?? const {};
    final label = '${prof['label'] ?? 'Persona'}';
    final k = kind;
    final (icon, text) = switch (k) {
      _Kind.changed => (Icons.change_circle_outlined, [if (item['attitude_changed'] == true) 'Sikap berubah', if (item['reason_changed'] == true) 'Alasan berubah'].join(' · ')),
      _Kind.rejection => (Icons.block, 'Penolakan belum berubah'),
      _Kind.missing => (Icons.help_outline, 'Tanggapan belum lengkap'),
      _Kind.same => (Icons.drag_handle, 'Tidak berubah'),
    };
    final old = item['old'] as Map?, nw = item['new'] as Map?;
    final emphasized = k == _Kind.changed;
    final card = Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
          color: Tok.white,
          border: Border.all(color: k == _Kind.same ? Tok.divider : (k == _Kind.changed ? Tok.greenText : Tok.brown700), width: k == _Kind.same ? 1 : 1.5),
          borderRadius: BorderRadius.circular(Tok.rCard),
          boxShadow: [BoxShadow(color: Tok.brown900.withValues(alpha: .05), blurRadius: 16, offset: const Offset(0, 6))]),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(children: [
          CircleAvatar(radius: 16, backgroundColor: Tok.surface2, child: Text(label[0].toUpperCase(), style: ts(13, FontWeight.w700))),
          const SizedBox(width: 10),
          Expanded(child: Text(label, style: ts(14, FontWeight.w700))),
        ]),
        const SizedBox(height: 6),
        Row(children: [Icon(icon, size: 16), const SizedBox(width: 6), Expanded(child: Text(text, key: Key('kind-${item['persona_id']}'), style: ts(13, FontWeight.w700)))]),
        if (k == _Kind.changed && item['attitude_changed'] == true)
          Padding(padding: const EdgeInsets.only(top: 2), child: Text('${old?['attitude']} → ${nw?['attitude']}', style: ts(13, FontWeight.w600))),
        const SizedBox(height: Tok.s12),
        if (k == _Kind.same || k == _Kind.rejection)
          // identical on both sides: said once, nothing is hidden
          _Side(title: 'Versi $from dan versi $to (sama)', side: nw, version: to)
        else
        LayoutBuilder(builder: (context, box) {
          final oldSide = _Side(title: 'Versi $from (lama)', side: old, version: from);
          final newSide = _Side(title: 'Versi $to (baru)', side: nw, version: to, highlight: emphasized);
          final newWrapped = emphasized ? _Reveal(animKey: '$from-$to-${item['persona_id']}', ctl: ctl, child: newSide) : newSide;
          if (box.maxWidth >= 560) {
            return Row(crossAxisAlignment: CrossAxisAlignment.start, children: [Expanded(child: oldSide), const SizedBox(width: 12), Expanded(child: newWrapped)]);
          }
          return Column(children: [oldSide, const SizedBox(height: 10), newWrapped]);
        }),
      ]),
    );
    return Semantics(container: true, label: '$label: $text', child: card);
  }
}

class _Side extends StatelessWidget {
  const _Side({required this.title, required this.side, required this.version, this.highlight = false});
  final String title;
  final Map? side;
  final int version;
  final bool highlight;
  @override
  Widget build(BuildContext context) {
    final s = side;
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
          color: highlight ? Tok.lavender : Tok.chatBg,
          border: Border.all(color: highlight ? Tok.lavenderStroke : Tok.divider, width: highlight ? 2 : 1),
          borderRadius: BorderRadius.circular(Tok.rInput)),
      child: s == null
          ? Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(title, style: ts(12, FontWeight.w600, Tok.sub)),
              const SizedBox(height: 4),
              Text('Belum ada tanggapan persona ini pada versi $version.', style: ts(13, FontWeight.w500)),
            ])
          : Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(title, style: ts(12, FontWeight.w600, Tok.sub)),
              const SizedBox(height: 6),
              Wrap(spacing: 8, runSpacing: 4, crossAxisAlignment: WrapCrossAlignment.center, children: [AttitudeChip('${s['attitude']}'), OriginLabel(s['origin'] as String?)]),
              const SizedBox(height: 6),
              Text('${s['reason']}', style: ts(13, FontWeight.w400)),
              RefLink(type: 'reaksi', id: '${s['reaction_id']}', label: 'Bukti versi $version'),
            ]),
    );
  }
}

/// Plays once per (pair, persona) for a changed card: fade + 8 px slide of the NEW side. The old side is never
/// hidden or replaced. Reduced motion (or a card that already played) shows the final state at once.
class _Reveal extends StatefulWidget {
  const _Reveal({required this.animKey, required this.ctl, required this.child});
  final String animKey;
  final CompareCtl ctl;
  final Widget child;
  @override
  State<_Reveal> createState() => _RevealState();
}

class _RevealState extends State<_Reveal> with SingleTickerProviderStateMixin {
  late final AnimationController _c = AnimationController(vsync: this, duration: const Duration(milliseconds: 520), value: 1);
  late final Animation<double> _t = CurvedAnimation(parent: _c, curve: Curves.easeOutCubic);

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (widget.ctl.played.add(widget.animKey) && !MediaQuery.disableAnimationsOf(context)) _c.forward(from: 0);
  }

  @override
  void dispose() {
    _c.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => AnimatedBuilder(
        animation: _t,
        builder: (_, child) => Opacity(opacity: .3 + .7 * _t.value, child: Transform.translate(offset: Offset(0, 8 * (1 - _t.value)), child: child)),
        child: widget.child,
      );
}
