import 'package:material_ui/material_ui.dart';

import '../core/app_state.dart';
import '../core/models.dart';
import '../core/theme.dart';

/// Evidence-level origin. Three looks that differ by fill, border AND icon (never color alone):
/// Data Aktual = solid green, Simulasi AI = mint + stroke, Data Demo = solid brown (Figma Lencana tones).
class OriginLabel extends StatelessWidget {
  const OriginLabel(this.origin, {super.key});
  final String? origin;
  @override
  Widget build(BuildContext context) {
    final o = origin ?? '';
    final (bg, fg, border, icon, bw) = switch (o) {
      'Data Aktual' => (Tok.greenText, Tok.white, Tok.greenText, Icons.verified_outlined, 1.0),
      'Simulasi AI' => (Tok.mint, Tok.ink, Tok.mintLine, Icons.auto_awesome, 2.0),
      'Perkiraan' => (Tok.white, Tok.ink, Tok.line, Icons.trending_up, 1.0),
      'Data Demo' => (Tok.brown900, Tok.white, Tok.brown900, Icons.science_outlined, 1.0),
      _ => (Tok.white, Tok.sub, Tok.line, Icons.help_outline, 1.0),
    };
    return Semantics(
      label: 'Asal data: ${o.isEmpty ? 'tidak diketahui' : o}',
      excludeSemantics: true,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
        decoration: BoxDecoration(color: bg, borderRadius: BorderRadius.circular(Tok.rPill), border: Border.all(color: border, width: bw)),
        child: Row(mainAxisSize: MainAxisSize.min, children: [
          Icon(icon, size: 13, color: fg),
          const SizedBox(width: 4),
          Text(o.isEmpty ? 'Asal tidak diketahui' : o, style: ts(11, FontWeight.w600, fg)),
        ]),
      ),
    );
  }
}

/// Verification note sent by the API (e.g. "tautan dicatat pemilik, belum diperiksa sistem").
class VerificationNote extends StatelessWidget {
  const VerificationNote(this.text, {super.key});
  final String? text;
  @override
  Widget build(BuildContext context) => text == null
      ? const SizedBox.shrink()
      : Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
          const Icon(Icons.rule, size: 14, color: Tok.sub),
          const SizedBox(width: 4),
          Expanded(child: Text(text!, style: ts(12, FontWeight.w400, Tok.sub))),
        ]);
}

/// Business / product / version shown on every product-bound screen. Older versions are read-only and say so.
/// With more than one business it offers the smallest switch (needed for the demo workspace).
class ContextBar extends StatelessWidget {
  const ContextBar({super.key, required this.product, this.showVersions = true, this.versionName});
  final Product product;

  /// Name of the SELECTED version (an older version may carry another name than the latest).
  final String? versionName;
  final bool showVersions;
  @override
  Widget build(BuildContext context) {
    final app = AppScope.of(context);
    final b = app.business;
    final no = app.versionNoFor(product);
    final old = no != product.latest.versionNo;
    return Container(
      width: double.infinity,
      color: Tok.chatBg,
      padding: const EdgeInsets.fromLTRB(Tok.s20, 8, Tok.s20, 8),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(children: [
          Expanded(
            child: Wrap(spacing: 8, runSpacing: 4, crossAxisAlignment: WrapCrossAlignment.center, children: [
              Text(b?.name ?? '', style: ts(12, FontWeight.w600, Tok.sub)),
              if (b?.isDemo ?? false) const OriginLabel('Data Demo'),
            ]),
          ),
          if (app.businesses.length > 1) BusinessSwitcher(app: app),
        ]),
        Text(showVersions ? '${versionName ?? product.latest.name} · versi $no${old ? ' (versi lama, hanya dibaca)' : ''}' : product.latest.name, style: ts(14, FontWeight.w700)),
        if (showVersions && product.versionCount > 1) ...[
          const SizedBox(height: 6),
          Wrap(spacing: 6, children: [
            for (final i in product.versionNos)
              ChoiceChip(
                label: Text('Versi $i'),
                selected: i == no,
                onSelected: (_) => app.chooseVersion(product.id, i),
              ),
          ]),
        ],
      ]),
    );
  }
}

class BusinessSwitcher extends StatelessWidget {
  const BusinessSwitcher({super.key, required this.app});
  final AppState app;
  @override
  Widget build(BuildContext context) => PopupMenuButton<String>(
        tooltip: 'Ganti usaha',
        onSelected: app.switchBusiness,
        child: ConstrainedBox(
          constraints: const BoxConstraints(minHeight: 48, minWidth: 48),
          child: Row(mainAxisSize: MainAxisSize.min, children: [
            const Icon(Icons.swap_horiz, size: 20),
            const SizedBox(width: 4),
            Text('Ganti usaha', style: ts(12, FontWeight.w600)),
            const SizedBox(width: 4),
          ]),
        ),
        itemBuilder: (_) => [
          for (final x in app.businesses)
            PopupMenuItem(
              value: x.id,
              child: Text('${x.name}${x.isDemo ? ' · Data Demo' : ''}${x.id == app.business?.id ? ' (aktif)' : ''}',
                  style: ts(14, x.id == app.business?.id ? FontWeight.w700 : FontWeight.w400)),
            ),
        ],
      );
}

/// Two-option segmented control (48 px targets, selected state by fill + weight).
class Segments extends StatelessWidget {
  const Segments({super.key, required this.labels, required this.index, required this.onChanged});
  final List<String> labels;
  final int index;
  final ValueChanged<int> onChanged;
  @override
  Widget build(BuildContext context) => Container(
        padding: const EdgeInsets.all(4),
        decoration: BoxDecoration(color: Tok.surface2, borderRadius: BorderRadius.circular(Tok.rInput)), // Figma Segmen: cream rail, white selected tab
        child: Row(children: [
          for (var i = 0; i < labels.length; i++)
            Expanded(
              child: Semantics(
                button: true,
                selected: i == index,
                child: TextButton(
                  style: ButtonStyle(
                    minimumSize: const WidgetStatePropertyAll(Size(48, 44)),
                    shape: WidgetStatePropertyAll(RoundedRectangleBorder(borderRadius: BorderRadius.circular(10))),
                    backgroundColor: WidgetStatePropertyAll(i == index ? Tok.white : const Color(0x00000000)),
                    foregroundColor: WidgetStatePropertyAll(i == index ? Tok.ink : Tok.sub),
                    textStyle: WidgetStatePropertyAll(ts(15, i == index ? FontWeight.w700 : FontWeight.w500)),
                    side: WidgetStateProperty.resolveWith((s) => s.contains(WidgetState.focused) ? const BorderSide(color: Tok.focus, width: 2) : null),
                  ),
                  onPressed: () => onChanged(i),
                  child: Text(labels[i], textAlign: TextAlign.center),
                ),
              ),
            ),
        ]),
      );
}

/// Shown when the screen needs an active product and there is none.
class NoProduct extends StatelessWidget {
  const NoProduct({super.key, required this.what});
  final String what;
  @override
  Widget build(BuildContext context) => Center(
        child: Padding(
          padding: const EdgeInsets.all(Tok.s24),
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            Text('Belum ada produk', style: ts(18, FontWeight.w700)),
            const SizedBox(height: 8),
            Text('$what Tambahkan produk dari Beranda dulu.', textAlign: TextAlign.center, style: ts(14, FontWeight.w400, Tok.sub)),
          ]),
        ),
      );
}

const _interpLabels = {
  'tanggal': 'Tanggal', 'jumlah': 'Jumlah', 'harga_satuan': 'Harga satuan', 'satuan': 'Satuan', 'varian': 'Varian',
  'pemakaian_puncak': 'Pemakaian puncak', 'kapasitas': 'Kapasitas', 'peran': 'Peran', 'sumber': 'Sumber', 'versi': 'Versi',
};

/// One import-preview row as the owner reads it ("Tanggal 2026-12-01 · Jumlah 5"): backend keys become Indonesian labels.
String interpretedLine(Map interpreted) => interpreted.entries
    .where((e) => e.value != null && e.value != false)
    .map((e) {
      final k = '${e.key}';
      final label = _interpLabels[k] ?? (k.isEmpty ? k : '${k[0].toUpperCase()}${k.substring(1)}'.replaceAll('_', ' '));
      return '$label ${e.value}';
    })
    .join(' · ');
