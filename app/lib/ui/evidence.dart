import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';
import 'package:url_launcher/url_launcher.dart';

import '../core/analysis.dart';
import '../core/api.dart';
import '../core/app_state.dart';
import '../core/theme.dart';
import '../core/ops.dart' show fmtDate, fmtWhole;
import 'labels.dart';
import 'trend_chart.dart' show dayLabels;
import 'widgets.dart';

/// Wraps a screen body. Evidence opens beside the content on wide screens (>= 840) and in a bottom sheet
/// on phones. Escape / Android back / the close button close it and focus returns to the control that opened it.
class EvidenceScope extends StatefulWidget {
  const EvidenceScope({super.key, required this.child});
  final Widget child;
  static EvidenceScopeState of(BuildContext c) => c.findAncestorStateOfType<EvidenceScopeState>()!;
  @override
  State<EvidenceScope> createState() => EvidenceScopeState();
}

class EvidenceScopeState extends State<EvidenceScope> {
  String? openId;
  FocusNode? _origin;

  bool get _wide => MediaQuery.sizeOf(context).width >= Tok.phoneBreakpoint;

  void open(String id, FocusNode origin) {
    _origin = origin;
    if (_wide) {
      setState(() => openId = id);
    } else {
      showModalBottomSheet<void>(
        context: context,
        isScrollControlled: true,
        showDragHandle: true,
        backgroundColor: Tok.white,
        constraints: BoxConstraints(maxHeight: MediaQuery.sizeOf(context).height * .8),
        builder: (c) => EvidencePanel(id: id, onClose: () => Navigator.of(c).pop(), asSheet: true),
      ).whenComplete(_restoreFocus);
    }
  }

  void close() {
    if (openId == null) return;
    setState(() => openId = null);
    WidgetsBinding.instance.addPostFrameCallback((_) => _restoreFocus());
  }

  void _restoreFocus() {
    final n = _origin;
    if (n != null && n.canRequestFocus && n.context != null) n.requestFocus();
  }

  @override
  Widget build(BuildContext context) {
    final panel = openId;
    return PopScope(
      canPop: panel == null,
      onPopInvokedWithResult: (didPop, _) {
        if (!didPop) close(); // Android back closes the evidence first
      },
      child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Expanded(child: widget.child),
        if (panel != null && _wide) ...[
          const VerticalDivider(width: 1),
          SizedBox(width: 360, child: EvidencePanel(key: ValueKey(panel), id: panel, onClose: close)),
        ],
      ]),
    );
  }
}

/// Button that opens one piece of evidence and remembers itself as the focus origin.
class EvidenceLink extends StatefulWidget {
  const EvidenceLink({super.key, required this.evidenceId, this.label = 'Lihat bukti'});
  final String evidenceId, label;
  @override
  State<EvidenceLink> createState() => _EvidenceLinkState();
}

class _EvidenceLinkState extends State<EvidenceLink> {
  final _node = FocusNode(debugLabel: 'evidence-origin');
  @override
  void dispose() {
    _node.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => TextButton.icon(
        focusNode: _node,
        style: ButtonStyle(
          minimumSize: const WidgetStatePropertyAll(Size(48, 48)),
          padding: const WidgetStatePropertyAll(EdgeInsets.only(right: 12)),
          foregroundColor: const WidgetStatePropertyAll(Tok.ink),
          side: WidgetStateProperty.resolveWith(
              (s) => s.contains(WidgetState.focused) ? const BorderSide(color: Tok.focus, width: 2) : null),
        ),
        icon: const Icon(Icons.fact_check_outlined, size: 18),
        label: Text(widget.label, style: ts(13, FontWeight.w600).copyWith(decoration: TextDecoration.underline)),
        onPressed: () => EvidenceScope.of(context).open(widget.evidenceId, _node),
      );
}

/// Opens any typed reference (reaksi, pesan, hipotesis, uji_nyata, kriteria, hitungan, pesaing) of a recommendation.
class RefLink extends StatelessWidget {
  const RefLink({super.key, required this.type, required this.id, this.label = 'Lihat bukti'});
  final String type, id, label;
  @override
  Widget build(BuildContext context) => EvidenceLink(evidenceId: 'ref:$type:$id', label: label);
}

class EvidencePanel extends StatefulWidget {
  const EvidencePanel({super.key, required this.id, required this.onClose, this.asSheet = false});
  final String id;
  final VoidCallback onClose;
  final bool asSheet;
  @override
  State<EvidencePanel> createState() => _EvidencePanelState();
}

/// A forecast source has not happened: never "Data Aktual" (demo stays "Data Demo").
String? _refOrigin(Map e) => e['kind'] == 'prediksi' && e['origin'] != 'Data Demo' ? 'Perkiraan' : e['origin'] as String?;

class _EvidencePanelState extends State<EvidencePanel> {
  Widget _refBody(Json e) {
    final url = e['url'] as String?;
    final isUrl = url != null && (url.startsWith('http://') || url.startsWith('https://'));
    final demo = e['origin'] == 'Data Demo';
    final date = '${e['date'] ?? ''}'.split('T').first;
    return CallbackShortcuts(
      bindings: {const SingleActivator(LogicalKeyboardKey.escape): widget.onClose},
      child: FocusScope(
        child: Container(
          color: Tok.white,
          child: ListView(padding: const EdgeInsets.all(Tok.s20), children: [
            Row(children: [
              Expanded(child: Semantics(header: true, child: Text('Bukti: ${e['label']}', style: ts(17, FontWeight.w700)))),
              IconButton(
                autofocus: !widget.asSheet,
                tooltip: 'Tutup bukti',
                icon: const Icon(Icons.close),
                onPressed: widget.onClose,
                style: const ButtonStyle(minimumSize: WidgetStatePropertyAll(Size(48, 48))),
              ),
            ]),
            Wrap(spacing: 8, runSpacing: 4, children: [
              if (e['origin'] != null) OriginLabel(e['origin'] as String?),
              if (e['superseded'] == true) const Pill('Digantikan', dark: true),
            ]),
            if (e['superseded'] == true) ...[
              const SizedBox(height: 8),
              Notice('${e['note']}', error: false),
            ],
            const SizedBox(height: 12),
            if (_versionNo != null) ...[ // reviews belong to the product, not to a version: no placeholder row
              Text('Versi produk', style: ts(12, FontWeight.w600, Tok.sub)),
              Text('Versi $_versionNo', style: ts(13, FontWeight.w400)),
              const SizedBox(height: 12),
            ],
            Text('Tanggal', style: ts(12, FontWeight.w600, Tok.sub)),
            Text(date.isEmpty ? '-' : date, style: ts(13, FontWeight.w400)),
            const SizedBox(height: 12),
            Text('Teks asli', style: ts(12, FontWeight.w600, Tok.sub)),
            Container(
              width: double.infinity,
              padding: const EdgeInsets.all(12),
              decoration: BoxDecoration(color: Tok.chatBg, border: Border.all(color: Tok.divider), borderRadius: BorderRadius.circular(Tok.rInput)),
              child: SelectableText('${e['text']}', style: ts(13, FontWeight.w400)),
            ),
            if (!demo)
              for (final u in {if (isUrl) url, for (final x in (e['urls'] as List? ?? const [])) if ('$x'.startsWith('http')) '$x'})
                Align(alignment: Alignment.centerLeft, child: LinkButton('Buka sumber: ${u.replaceFirst(RegExp(r'^https?://'), '')}', onPressed: () => _open(u), align: Alignment.centerLeft)),
          ]),
        ),
      ),
    );
  }


  /// Source of a data-chat answer: the daily rows, the forecast, the variants or the review quotes the answer was made from.
  Widget _dcBody(Json? e) {
    final rows = [for (final r in (e?['rows'] as List? ?? const [])) r as Json];
    final basis = [for (final r in (e?['basis'] as List? ?? const [])) r as Json];
    final kind = '${e?['kind']}';
    Widget line(String a, String b, String c) => Container(
          padding: const EdgeInsets.symmetric(vertical: 6),
          decoration: const BoxDecoration(border: Border(bottom: BorderSide(color: Tok.divider))),
          child: Row(children: [
            SizedBox(width: 96, child: Text(a, style: ts(12, FontWeight.w500))),
            Expanded(child: Text(b, style: ts(12, FontWeight.w400))),
            Text(c, style: ts(12, FontWeight.w600)),
          ]),
        );
    Widget day(Json r) => line(fmtDate(r['date']), dayLabels['${r['status']}'] ?? (kind == 'prediksi' ? 'Prediksi' : ''), r['units'] == null ? '-' : fmtWhole(r['units']));
    return CallbackShortcuts(
      bindings: {const SingleActivator(LogicalKeyboardKey.escape): widget.onClose},
      child: FocusScope(
        child: Container(
          color: Tok.white,
          child: ListView(padding: const EdgeInsets.all(Tok.s20), children: [
            Row(children: [
              Expanded(child: Semantics(header: true, child: Text('Sumber: ${e?['label'] ?? ''}', style: ts(17, FontWeight.w700)))),
              IconButton(
                autofocus: !widget.asSheet,
                tooltip: 'Tutup bukti',
                icon: const Icon(Icons.close),
                onPressed: widget.onClose,
                style: const ButtonStyle(minimumSize: WidgetStatePropertyAll(Size(48, 48))),
              ),
            ]),
            if (_loading) const Padding(padding: EdgeInsets.all(24), child: Center(child: CircularProgressIndicator())),
            if (_err != null) Notice(_err!, action: _load),
            if (e != null) ...[
              Align(alignment: Alignment.centerLeft, child: OriginLabel(_refOrigin(e))),
              const SizedBox(height: 12),
              if (kind == 'ulasan')
                for (final r in rows)
                  Container(
                    width: double.infinity,
                    margin: const EdgeInsets.only(bottom: 8),
                    padding: const EdgeInsets.all(10),
                    decoration: BoxDecoration(color: Tok.chatBg, border: Border.all(color: Tok.divider), borderRadius: BorderRadius.circular(Tok.rInput)),
                    child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                      SelectableText('"${r['text'] ?? r['reason_not_buying'] ?? ''}"', style: ts(13, FontWeight.w400)),
                      Text('${fmtDate(r['date'])} · ${r['source'] ?? ''}', style: ts(11, FontWeight.w400, Tok.sub)),
                    ]),
                  )
              else if (kind == 'varian') ...[
                Text('Terjual per varian', style: ts(12, FontWeight.w600, Tok.sub)),
                for (final r in rows) line('${r['name']}', '', fmtWhole(r['units'])),
              ] else ...[
                Text(kind == 'prediksi' ? 'Prediksi per hari' : 'Jumlah per hari', style: ts(12, FontWeight.w600, Tok.sub)),
                for (final r in rows) day(r),
                if (basis.isNotEmpty) ...[
                  const SizedBox(height: 12),
                  Text('Dasar perhitungan: 30 hari terakhir', style: ts(12, FontWeight.w600, Tok.sub)),
                  for (final r in basis) day(r),
                ],
              ],
              if (e['note'] != null) ...[const SizedBox(height: 12), Text('${e['note']}', style: ts(12, FontWeight.w400, Tok.sub))],
            ],
          ]),
        ),
      ),
    );
  }

  Json? _e;
  String? _err;
  bool _loading = true;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  Future<void> _load() async {
    final app = AppScope.read(context);
    setState(() {
      _loading = true;
      _err = null;
    });
    try {
      final b = '/businesses/${app.business!.id}';
      if (_isDc) { // "dc:<product>:<message>:<n>" = one source of a Tanya Data Usaha answer
        final x = widget.id.split(':');
        final j = await app.api.get('$b/products/${x[1]}/data-chat/messages/${x[2]}/refs/${x[3]}') as Json;
        if (mounted) setState(() => _e = j);
        if (mounted) setState(() => _loading = false);
        return;
      }
      final j = await app.api.get(_isRef ? '$b/refs/${widget.id.split(':')[1]}/${widget.id.split(':')[2]}' : '$b/evidence/${widget.id}') as Json;
      if (_isRef) await _versionOf(app, j);
      if (mounted) setState(() => _e = j);
    } on NetworkFailure {
      if (mounted) setState(() => _err = 'Bukti belum dapat dimuat. Periksa koneksi.');
    } on ApiException catch (e) {
      if (mounted) setState(() => _err = e.message);
    }
    if (mounted) setState(() => _loading = false);
  }

  bool get _isRef => widget.id.startsWith('ref:');
  bool get _isDc => widget.id.startsWith('dc:');
  int? _versionNo;

  Future<void> _versionOf(AppState app, Json j) async {
    try {
      final vs = await app.api.get('/businesses/${app.business!.id}/products/${j['product_id']}/versions') as Json;
      for (final v in (vs['versions'] as List)) {
        if (v['version_id'] == j['version_id']) _versionNo = (v['version_no'] as num).toInt();
      }
    } on ApiException {
      // the version number is a convenience; the ref itself is already loaded
    }
  }

  Future<void> _open(String url) async {
    final u = Uri.tryParse(url);
    if (u == null || !(u.scheme == 'https' || u.scheme == 'http')) return;
    // external app / new tab, never inside the app's own view
    await launchUrl(u, mode: LaunchMode.externalApplication);
  }

  @override
  Widget build(BuildContext context) {
    final e = _e;
    if (_isRef && e != null) return _refBody(e);
    if (_isDc) return _dcBody(e);
    final url = e?['source_ref'] as String?;
    final isUrl = url != null && (url.startsWith('http://') || url.startsWith('https://'));
    final demo = e?['verification'] == 'data_demo';
    return CallbackShortcuts(
      bindings: {const SingleActivator(LogicalKeyboardKey.escape): widget.onClose},
      child: FocusScope(
        child: Container(
          color: Tok.white,
          child: ListView(padding: const EdgeInsets.all(Tok.s20), children: [
            Row(children: [
              Expanded(child: Semantics(header: true, child: Text('Bukti', style: ts(17, FontWeight.w700)))),
              IconButton(
                autofocus: !widget.asSheet,
                tooltip: 'Tutup bukti',
                icon: const Icon(Icons.close),
                onPressed: widget.onClose,
                style: const ButtonStyle(minimumSize: WidgetStatePropertyAll(Size(48, 48))),
              ),
            ]),
            if (_loading) const Padding(padding: EdgeInsets.all(24), child: Center(child: CircularProgressIndicator())),
            if (_err != null) Notice(_err!, action: _load),
            if (e != null) ...[
              Wrap(spacing: 8, runSpacing: 4, children: [OriginLabel(_refOrigin(e)), Pill('${e['kind']}')]),
              const SizedBox(height: 8),
              VerificationNote(e['verification_label'] as String?),
              const SizedBox(height: 12),
              Text('Sumber', style: ts(12, FontWeight.w600, Tok.sub)),
              SelectableText('${e['source_ref']}', style: ts(13, FontWeight.w400)),
              if (isUrl && !demo)
                Align(alignment: Alignment.centerLeft, child: LinkButton('Buka sumber di tab baru', onPressed: () => _open(url), align: Alignment.centerLeft))
              else if (isUrl && demo)
                Text('Tautan contoh Data Demo: bukan sumber nyata, tidak dibuka.', style: ts(12, FontWeight.w400, Tok.sub)),
              const SizedBox(height: 12),
              Text('Dicatat', style: ts(12, FontWeight.w600, Tok.sub)),
              Text('${e['observed_at'] ?? '-'}', style: ts(13, FontWeight.w400)),
              if (e['period_start'] != null) Text('Periode: ${e['period_start']} sampai ${e['period_end']}', style: ts(13, FontWeight.w400)),
              const SizedBox(height: 12),
              Text('Cuplikan', style: ts(12, FontWeight.w600, Tok.sub)),
              Container(
                width: double.infinity,
                padding: const EdgeInsets.all(12),
                decoration: BoxDecoration(color: Tok.chatBg, border: Border.all(color: Tok.divider), borderRadius: BorderRadius.circular(Tok.rInput)),
                child: SelectableText('${e['snippet'] ?? 'Tidak ada cuplikan.'}', style: ts(13, FontWeight.w400)),
              ),
            ],
          ]),
        ),
      ),
    );
  }
}
