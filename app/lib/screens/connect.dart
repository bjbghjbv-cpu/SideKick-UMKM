import 'dart:convert';

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../core/analysis.dart';
import '../core/api.dart';
import '../core/app_state.dart';
import '../core/models.dart';
import '../core/picker.dart';
import '../core/postrelease.dart';
import '../core/theme.dart';
import '../ui/labels.dart';
import '../ui/mascot.dart';
import '../ui/widgets.dart';
import 'import_read.dart';
import 'ready.dart';

String _today() {
  final n = DateTime.now();
  String two(int x) => x.toString().padLeft(2, '0');
  return '${n.year}-${two(n.month)}-${two(n.day)}';
}

const _kinds = {
  'transaksi': ('Riwayat penjualan', 'Wajib: tanggal dan jumlah terjual. Opsional: harga, varian. Unggah CSV dengan kolom bebas atau isi manual.'),
  'ulasan': ('Ulasan pelanggan', 'Bawa CSV sendiri dengan kolom bebas; perlu tanggal dan isi ulasan. Atau tulis satu per satu.'),
  'dataset': ('Dataset usaha', 'Tabel harga, biaya, laba, dan margin tanpa tanggal. Dianalisis terpisah, bukan dihitung sebagai penjualan.'),
};

final _dense = buttonStyle(filled: false).copyWith(
    minimumSize: const WidgetStatePropertyAll(Size(48, 44)),
    padding: const WidgetStatePropertyAll(EdgeInsets.symmetric(horizontal: 12)),
    textStyle: WidgetStatePropertyAll(ts(14, FontWeight.w600)));

/// Not offered in the main list any more; shown under "Lainnya (opsional)" and whenever old stock was already imported.
const _stokKind = ('Stok per varian', 'Opsional. Perlu tanggal dan sisa stok. Prediksi tidak membutuhkannya.');

const _kindIcon = {'transaksi': Icons.receipt_long_outlined, 'stok': Icons.inventory_2_outlined, 'ulasan': Icons.chat_bubble_outline, 'dataset': Icons.insights_outlined};

/// 01.7 Hubungkan Data. Per-source status comes from GET sources, never a constant.
class ConnectDataScreen extends StatefulWidget {
  const ConnectDataScreen({super.key, required this.productId, this.picker = pickCsvFile});
  final String productId;
  final CsvPicker picker;
  @override
  State<ConnectDataScreen> createState() => _ConnectDataScreenState();
}

class _ConnectDataScreenState extends State<ConnectDataScreen> {
  late final PostCtl _ctl = postCtl(AppScope.read(context), widget.productId);
  bool _marking = false, _more = false;

  @override
  void initState() {
    super.initState();
    _ctl.addListener(_rebuild);
    WidgetsBinding.instance.addPostFrameCallback((_) => _boot());
  }

  Future<void> _boot() => _ctl.load(); // the database records the release of a product saved as "Sudah dijual"

  Future<void> _mark(Product p) async {
    setState(() => _marking = true);
    try {
      await _ctl.markReleased(p.latest.versionNo);
    } on ApiException {
      // the explicit button below stays available
    } on NetworkFailure {
      // same
    }
    if (mounted) setState(() => _marking = false);
  }

  void _rebuild() {
    if (mounted) setState(() {});
  }

  @override
  void dispose() {
    _ctl.removeListener(_rebuild);
    super.dispose();
  }

  Product? get _product {
    for (final p in AppScope.read(context).products) {
      if (p.id == widget.productId) return p;
    }
    return null;
  }

  /// Unggah CSV opens the system dialog first; closing it changes nothing. A chosen file goes straight to the preview.
  Future<void> _upload(String kind, FocusNode back) async {
    final f = await widget.picker();
    if (f == null || !mounted) return;
    await _open(kind, back, file: f);
  }

  String? _saved; // set only after the backend confirmed the write; shown as the happy state below

  Future<void> _open(String kind, FocusNode back, {PickedFile? file}) async {
    _saved = null;
    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      showDragHandle: true,
      backgroundColor: Tok.white,
      constraints: BoxConstraints(maxWidth: 560, maxHeight: MediaQuery.sizeOf(context).height * .92),
      builder: (c) => ImportPanel(ctl: _ctl, kind: kind, file: file, onClose: () => Navigator.of(c).pop(), onSaved: (m) => _saved = m),
    );
    if (mounted && _saved != null) setState(() {});
    if (back.canRequestFocus && back.context != null) back.requestFocus();
  }

  Future<void> _showDataset(String id) => showModalBottomSheet<void>(
        context: context,
        isScrollControlled: true,
        showDragHandle: true,
        backgroundColor: Tok.white,
        constraints: BoxConstraints(maxWidth: 560, maxHeight: MediaQuery.sizeOf(context).height * .92),
        builder: (c) => DatasetSheet(detail: _ctl.datasetDetail(id), onClose: () => Navigator.of(c).pop()),
      );

  void _analyse() {
    AppScope.read(context).selectProduct(widget.productId);
    Navigator.of(context).push(MaterialPageRoute(builder: (_) => ReadyScreen(productId: widget.productId))); // 01.8, then the analysis
  }

  @override
  Widget build(BuildContext context) {
    final app = AppScope.of(context);
    final p = _product;
    final demo = app.business?.isDemo ?? false;
    return ScreenFrame(
      title: 'Data usahamu',
      large: true,
      top: const Color(0xFFC9EDD6),
      child: ListView(padding: const EdgeInsets.fromLTRB(Tok.s20, 0, Tok.s20, Tok.s20), children: [
        if (p != null) ClipRRect(borderRadius: BorderRadius.circular(Tok.rCard), child: ContextBar(product: p, showVersions: false)),
        const SizedBox(height: Tok.s12),
        if (_ctl.loadError != null) ...[StateCard(kind: StateKind.failed, title: 'Data usaha belum dapat dimuat', body: _ctl.loadError!, action: _ctl.load), const SizedBox(height: Tok.s12)],
        if (!_ctl.loaded && _ctl.loadError == null) const StateCard(kind: StateKind.loading, title: 'Memuat sumber data...'),
        if (_saved != null) ...[StateCard(key: const Key('import-saved'), kind: StateKind.success, title: 'Data tersimpan', body: _saved), const SizedBox(height: Tok.s12)],
        if (_ctl.loaded) ...[
          if (_ctl.release == null && p != null) ...[
            Notice('Produk ini belum ditandai sudah dijual. Tandai versi ${p.latest.versionNo} sebagai versi yang dijual agar ulasan dan penjualan terkait dengan versi itu.',
                error: false, action: _marking ? null : () => _mark(p), actionLabel: 'Tandai versi ${p.latest.versionNo} sudah dijual'),
            const SizedBox(height: Tok.s12),
          ] else if (_ctl.release != null) ...[
            Text('Dijual sejak ${_ctl.release!['released_on']} · versi ${_ctl.release!['version_no']}', style: ts(13, FontWeight.w500, Tok.sub)),
            const SizedBox(height: Tok.s12),
          ],
          Padding(padding: const EdgeInsets.fromLTRB(16, 0, 0, 6), child: Semantics(header: true, child: Text('SUMBER DATA', style: ts(12, FontWeight.w600, Tok.sub).copyWith(letterSpacing: .6)))),
          Container(
            decoration: BoxDecoration(color: Tok.white, borderRadius: BorderRadius.circular(16)),
            child: Column(children: [
              for (final (i, e) in _kinds.entries.indexed) ...[
                if (i > 0) const Divider(indent: 60),
                _SourceCard(kind: e.key, title: e.value.$1, body: e.value.$2, ctl: _ctl, onUpload: _upload, onManual: _open, onDataset: _showDataset),
              ],
            ]),
          ),
          if (_more || _ctl.has('stok')) Container(
            margin: const EdgeInsets.only(top: Tok.s12),
            decoration: BoxDecoration(color: Tok.white, borderRadius: BorderRadius.circular(16)),
            child: _SourceCard(kind: 'stok', title: _stokKind.$1, body: _stokKind.$2, ctl: _ctl, onUpload: _upload, onManual: _open, onDataset: _showDataset),
          ),
          if (!_more && !_ctl.has('stok')) LinkButton('Lainnya (opsional)', onPressed: () => setState(() => _more = true), align: Alignment.centerLeft),
          const SizedBox(height: Tok.s16),
          if (demo) Container(
            padding: const EdgeInsets.all(14),
            decoration: BoxDecoration(color: Tok.mint, borderRadius: BorderRadius.circular(Tok.rBubble)),
            child: Row(children: [
              const Mascot(size: 84, idlePose: 'kotak_roti'),
              const SizedBox(width: 12),
              Expanded(
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Text('Usaha ini berisi Data Demo', style: ts(14, FontWeight.w700)),
                  const SizedBox(height: 2),
                  Text('Analisis ulasan di usaha demo memakai fixture dan berlabel Data Demo, bukan hasil pasar nyata.', style: ts(13, FontWeight.w400)),
                  const SizedBox(height: 6),
                  const OriginLabel('Data Demo'),
                ]),
              ),
            ]),
          ),
          const SizedBox(height: Tok.s16),
          PrimaryButton('Analisis Sekarang', onPressed: _ctl.hasAny ? _analyse : null),
          if (!_ctl.hasAny)
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: Text('Unggah atau isi salah satu sumber di atas dulu.', textAlign: TextAlign.center, style: ts(13, FontWeight.w400, Tok.sub)),
            ),
        ],
      ]),
    );
  }
}

class _SourceCard extends StatefulWidget {
  const _SourceCard({required this.kind, required this.title, required this.body, required this.ctl, required this.onUpload, required this.onManual, required this.onDataset});
  final String kind, title, body;
  final PostCtl ctl;
  final Future<void> Function(String, FocusNode) onUpload, onManual;
  final Future<void> Function(String) onDataset;
  @override
  State<_SourceCard> createState() => _SourceCardState();
}

class _SourceCardState extends State<_SourceCard> {
  final _node = FocusNode(debugLabel: 'source-origin');
  @override
  void dispose() {
    _node.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final has = widget.ctl.has(widget.kind);
    return Container(
      padding: const EdgeInsets.all(14),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Container(
              width: 32,
              height: 32,
              margin: const EdgeInsets.only(right: 14),
              decoration: BoxDecoration(color: Tok.surface2, borderRadius: BorderRadius.circular(8)),
              child: ExcludeSemantics(child: Icon(_kindIcon[widget.kind] ?? Icons.description_outlined, size: 20, color: Tok.brown700))),
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Semantics(header: true, child: Text(widget.title, style: ts(16, FontWeight.w600))),
              const SizedBox(height: 4),
              Align(alignment: Alignment.centerLeft, child: Pill(widget.ctl.statusOf(widget.kind), dark: has)), // under the title: a side badge squeezed the text to 5+ lines at 390
              const SizedBox(height: 4),
              Text(widget.body, style: ts(13, FontWeight.w400, Tok.sub)),
            ]),
          ),
        ]),
        const SizedBox(height: 8),
        Wrap(spacing: 8, runSpacing: 8, children: [
          OutlinedButton.icon(
            focusNode: _node,
            style: _dense,
            icon: const Icon(Icons.upload_file_outlined, size: 18),
            onPressed: () => widget.onUpload(widget.kind, _node),
            label: const Text('Unggah CSV'),
          ),
          if (widget.kind != 'dataset')
            OutlinedButton.icon(
              style: _dense,
              icon: const Icon(Icons.edit_outlined, size: 18),
              onPressed: () => widget.onManual(widget.kind, _node),
              label: Text(widget.kind == 'ulasan' ? 'Tambah ulasan' : 'Isi manual'),
            ),
          if (widget.kind == 'dataset')
            for (final d in widget.ctl.datasets)
              OutlinedButton.icon(
                style: _dense,
                icon: const Icon(Icons.insights_outlined, size: 18),
                onPressed: () => widget.onDataset('${d['dataset_id']}'),
                label: Text('Lihat analisis ${d['file_name'] ?? ''}'.trim()),
              ),
        ]),
      ]),
    );
  }
}

/// Preview a chosen CSV file or one hand-typed entry, then confirm. Nothing is written before confirm; closing writes nothing.
class ImportPanel extends StatefulWidget {
  const ImportPanel({super.key, required this.ctl, required this.kind, required this.onClose, this.onSaved, this.file});
  final PostCtl ctl;
  final String kind;
  final VoidCallback onClose;
  final ValueChanged<String>? onSaved;
  final PickedFile? file; // null = manual entry
  @override
  State<ImportPanel> createState() => _ImportPanelState();
}

class _ImportPanelState extends State<ImportPanel> {
  final _text = TextEditingController(), _date = TextEditingController(text: _today()), _src = TextEditingController(text: 'manual');
  final _variant = TextEditingController(), _qty = TextEditingController(), _price = TextEditingController();
  bool _busy = false, _replace = false;
  String? _err;
  Json? _preview;
  String? _previewed; // exact file text that was previewed: confirm sends this, never anything newer
  List<Map<String, String>>? _previewedRows;
  Json? _analysis; // what the server read from the chosen file (S2)
  late String _kind = widget.kind; // the use the owner confirms; the card only suggests
  Map<String, String> _map = {};
  Map<String, String>? _previewedMap;
  int _seq = 0; // a slower, older answer never replaces a newer one

  @override
  void initState() {
    super.initState();
    if (widget.file != null) WidgetsBinding.instance.addPostFrameCallback((_) => _checkFile());
  }

  @override
  void dispose() {
    for (final c in [_text, _date, _src, _variant, _qty, _price]) {
      c.dispose();
    }
    super.dispose();
  }

  bool get _isReview => widget.kind == 'ulasan';
  bool get _isStock => widget.kind == 'stok';
  bool get _isDataset => widget.file != null && _kind == 'dataset';
  String get _title => widget.kind == 'stok' ? _stokKind.$1 : _kinds[widget.kind]!.$1;

  List<Map<String, String>> _rows() {
    String? v(TextEditingController c) => c.text.trim().isEmpty ? null : c.text.trim();
    if (_isReview) return [{'tanggal': _date.text.trim(), 'ulasan': _text.text.trim(), 'sumber': v(_src) ?? 'manual', 'peran': 'pelanggan'}];
    return [
      {'tanggal': _date.text.trim(), 'jumlah': _qty.text.trim(), if (v(_variant) != null) 'varian': v(_variant)!, if (!_isStock && v(_price) != null) 'harga_satuan': v(_price)!, if (_replace && !_isStock) 'ganti_hari': 'ya'}
    ];
  }

  void _reset() => setState(() {
        _preview = null;
        _err = null;
      });

  String? _validateManual() {
    if (_isReview) return _text.text.trim().isEmpty ? 'Tulis isi ulasan dulu.' : null;
    if (_date.text.trim().isEmpty) return 'Isi tanggal dulu (TTTT-BB-HH, contoh 2026-11-28).';
    if (_qty.text.trim().isEmpty) return _isStock ? 'Isi sisa stok dulu.' : 'Isi jumlah terjual dulu.';
    return null;
  }

  /// Size and encoding are checked here, before any upload.
  Future<void> _checkFile() async {
    final f = widget.file!;
    if (f.size > maxImportBytes) return setState(() => _err = 'Berkas terlalu besar (maksimal 2 MB). Bagi menjadi beberapa berkas lalu unggah satu per satu.');
    setState(() => _busy = true);
    String text;
    try {
      text = utf8.decode(await f.read());
    } on FormatException {
      return setState(() {
        _busy = false;
        _err = 'Berkas harus berkode UTF-8. Simpan ulang dari Excel sebagai "CSV UTF-8".';
      });
    }
    if (text.trim().isEmpty) {
      return setState(() {
        _busy = false;
        _err = 'Berkas kosong. Isi berkas perlu baris judul kolom dan minimal satu baris data.';
      });
    }
    _previewed = text;
    try {
      final a = await widget.ctl.analyzeFile(text, f.name);
      if (!mounted) return;
      final uses = a['uses'] as Json;
      final pick = (uses[widget.kind] as Json)['ok'] == true ? widget.kind : ((a['recommended'] as String?) ?? widget.kind);
      setState(() {
        _analysis = a;
        _kind = pick;
        _map = {for (final e in ((uses[pick] as Json)['mapping'] as Map).entries) '${e.key}': '${e.value}'};
        _busy = false;
      });
      _autoCheck();
    } on ApiException catch (e) {
      if (mounted) {
        setState(() {
          _busy = false;
          _err = '${e.message} Belum ada yang tersimpan.';
        });
      }
    } on NetworkFailure {
      if (mounted) {
        setState(() {
          _busy = false;
          _err = 'Tidak dapat terhubung ke server. Belum ada yang tersimpan; coba lagi.';
        });
      }
    }
  }

  /// The preview runs as soon as the mapping is complete and unambiguous; changing a dropdown re-runs it.
  void _autoCheck() {
    if (_analysis != null && mappingReady(_kind, _map) && duplicatedRole(_map) == null) _check();
  }

  void _pickKind(String k) {
    final uses = _analysis!['uses'] as Json;
    setState(() {
      _kind = k;
      _map = {for (final e in ((uses[k] as Json)['mapping'] as Map).entries) '${e.key}': '${e.value}'};
      _preview = null;
      _err = null;
      _seq++;
    });
    _autoCheck();
  }

  void _setRole(String col, String role) {
    setState(() {
      if (role.isEmpty) {
        _map.remove(col);
      } else {
        _map[col] = role;
      }
      _preview = null;
      _err = null;
      _seq++;
    });
    _autoCheck();
  }

  Future<void> _check() async {
    final file = widget.file;
    if (file == null) {
      final v = _validateManual();
      if (v != null) return setState(() => _err = v);
    }
    final my = ++_seq;
    setState(() {
      _busy = true;
      _err = null;
    });
    final rows = file == null ? _rows() : null;
    final map = Map<String, String>.from(_map);
    try {
      final j = file == null
          ? await widget.ctl.importData(widget.kind, rows: rows, confirm: false)
          : _isDataset
              ? await widget.ctl.datasetCall('preview', _previewed!, map, file.name)
              : await widget.ctl.importData(_kind, csv: _previewed, mapping: map, confirm: false);
      if (mounted && my == _seq) {
        setState(() {
          _preview = j;
          _previewedRows = rows;
          _previewedMap = map;
        });
      }
    } on ApiException catch (e) {
      if (mounted && my == _seq) setState(() => _err = '${e.message} Belum ada yang tersimpan.');
    } on NetworkFailure {
      if (mounted && my == _seq) setState(() => _err = 'Tidak dapat terhubung ke server. Belum ada yang tersimpan; coba lagi.');
    }
    if (mounted && my == _seq) setState(() => _busy = false);
  }

  Future<void> _save() async {
    setState(() {
      _busy = true;
      _err = null;
    });
    try {
      final file = widget.file;
      final j = file == null
          ? await widget.ctl.importData(widget.kind, rows: _previewedRows, confirm: true)
          : _isDataset
              ? await widget.ctl.datasetCall('confirm', _previewed!, _previewedMap ?? _map, file.name)
              : await widget.ctl.importData(_kind, csv: _previewed, mapping: _previewedMap ?? _map, confirm: true);
      if (!mounted) return;
      final msg = _isDataset
          ? (j['already_saved'] == true ? 'Dataset ini sudah tersimpan; tidak ada yang ditambahkan.' : 'Dataset tersimpan: ${j['valid']} baris, 0 transaksi dibuat.')
          : '${j['accepted']} baris tersimpan.';
      widget.onSaved?.call(msg);
      widget.onClose();
      return;
    } on ApiException catch (e) {
      if (mounted) setState(() => _err = '${e.message} Belum ada yang tersimpan.');
    } on NetworkFailure {
      if (mounted) setState(() => _err = 'Tidak dapat terhubung ke server. Belum ada yang tersimpan; coba lagi.');
    }
    if (mounted) setState(() => _busy = false);
  }

  Widget _previewView(Json j) {
    final acc = (j['accepted'] as num).toInt(), dup = (j['duplicate'] as num).toInt(), rej = (j['rejected'] as num).toInt();
    final rows = [for (final r in j['rows'] as List) r as Json];
    final bad = rows.where((r) => r['status'] != 'diterima').toList();
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      const SizedBox(height: Tok.s16),
      Semantics(header: true, liveRegion: true, child: Text('Pratinjau: $acc baris siap disimpan', style: ts(15, FontWeight.w700))),
      Text('$acc diterima · $dup duplikat · $rej ditolak (dari ${j['total']} baris)', style: ts(13, FontWeight.w400, Tok.sub)),
      const SizedBox(height: 8),
      if (bad.isNotEmpty) ...[
        Text('Baris yang perlu diperbaiki', style: ts(13, FontWeight.w700)),
        for (final r in bad)
          Padding(
            padding: const EdgeInsets.only(top: 4),
            child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Icon(r['status'] == 'ditolak' ? Icons.error_outline : Icons.content_copy, size: 18, color: r['status'] == 'ditolak' ? Tok.error : Tok.sub),
              const SizedBox(width: 6),
              Expanded(child: Text('Baris ${r['row']} (${r['status']}): ${r['reason']}', style: ts(13, FontWeight.w500, r['status'] == 'ditolak' ? Tok.error : Tok.ink))),
            ]),
          ),
        const SizedBox(height: 8),
      ],
      Text('Cara baris diterima dibaca', style: ts(13, FontWeight.w700)),
      Container(
        margin: const EdgeInsets.only(top: 4),
        decoration: BoxDecoration(border: Border.all(color: Tok.divider), borderRadius: BorderRadius.circular(Tok.rInput)),
        child: Column(children: [
          for (final r in rows.where((x) => x['status'] == 'diterima'))
            Container(
              width: double.infinity,
              padding: const EdgeInsets.all(8),
              decoration: const BoxDecoration(border: Border(bottom: BorderSide(color: Tok.divider))),
              child: Text('Baris ${r['row']}: ${(r['interpreted'] as Map? ?? {}).entries.where((e) => e.value != null && e.value != false).map((e) => '${e.key} ${e.value}').join(' · ')}', style: ts(13, FontWeight.w400)),
            ),
        ]),
      ),
      if (j['truncated'] == true) Text('Hanya sebagian baris diterima yang ditampilkan.', style: ts(12, FontWeight.w400, Tok.sub)),
      const SizedBox(height: Tok.s12),
      if (acc == 0) const Notice('Tidak ada baris yang bisa disimpan. Perbaiki baris yang ditolak lalu periksa lagi.'),
    ]);
  }

  List<Widget> _manualFields() => _isReview
      ? [
          LabeledField(label: 'Isi ulasan', controller: _text, maxLines: 4, hint: 'Tulis ulasan pelanggan', onChanged: (_) => _reset()),
          const SizedBox(height: 8),
          LabeledField(label: 'Tanggal (TTTT-BB-HH, contoh 2026-11-28)', controller: _date, onChanged: (_) => _reset()),
          const SizedBox(height: 8),
          LabeledField(label: 'Sumber', controller: _src, hint: 'mis. marketplace, WhatsApp', onChanged: (_) => _reset()),
        ]
      : [
          LabeledField(label: 'Tanggal (TTTT-BB-HH, contoh 2026-11-28)', controller: _date, fieldKey: const ValueKey('manual-tanggal'), onChanged: (_) => _reset()),
          const SizedBox(height: 8),
          LabeledField(label: 'Varian (kosongkan bila tidak ada)', controller: _variant, fieldKey: const ValueKey('manual-varian'), onChanged: (_) => _reset()),
          const SizedBox(height: 8),
          LabeledField(label: _isStock ? 'Sisa stok' : 'Jumlah terjual', controller: _qty, fieldKey: const ValueKey('manual-jumlah'), keyboard: TextInputType.number, onChanged: (_) => _reset()),
          if (!_isStock) ...[
            const SizedBox(height: 8),
            LabeledField(label: 'Harga satuan (opsional)', controller: _price, fieldKey: const ValueKey('manual-harga'), keyboard: TextInputType.number, onChanged: (_) => _reset()),
            CheckboxListTile(
              key: const ValueKey('manual-ganti'),
              contentPadding: EdgeInsets.zero,
              controlAffinity: ListTileControlAffinity.leading,
              value: _replace,
              onChanged: (v) => setState(() {
                _replace = v ?? false;
                _preview = null;
                _err = null;
              }),
              title: Text('Ganti angka tanggal ini', style: ts(14, FontWeight.w600)),
              subtitle: Text('Angka ini menjadi penjualan hari itu, menggantikan angka lama (angka lama tetap tersimpan).', style: ts(12, FontWeight.w400, Tok.sub)),
            ),
          ],
        ];

  @override
  Widget build(BuildContext context) {
    final pv = _preview;
    final acc = pv == null ? 0 : ((_isDataset ? pv['valid'] : pv['accepted']) as num).toInt();
    final file = widget.file;
    return CallbackShortcuts(
      bindings: {const SingleActivator(LogicalKeyboardKey.escape): widget.onClose},
      child: FocusScope(
        child: Padding(
          padding: EdgeInsets.only(bottom: MediaQuery.viewInsetsOf(context).bottom),
          // the actions sit below the scrolling preview so "Simpan" stays reachable with 30+ rows
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            Flexible(
              child: ListView(shrinkWrap: true, padding: const EdgeInsets.fromLTRB(Tok.s20, 0, Tok.s20, Tok.s12), children: [
                Row(children: [
                  Expanded(child: Semantics(header: true, child: Text(file != null ? '$_title: ${file.name}' : '$_title: isi manual', style: ts(17, FontWeight.w700)))),
                  IconButton(tooltip: 'Tutup', icon: const Icon(Icons.close), onPressed: widget.onClose, style: const ButtonStyle(minimumSize: WidgetStatePropertyAll(Size(48, 48)))),
                ]),
                if (file == null) ..._manualFields(),
                if (_analysis != null) FileReadView(analysis: _analysis!, kind: _kind, mapping: _map, onKind: _pickKind, onMap: _setRole),
                if (file != null && _busy && pv == null) const StateCard(kind: StateKind.loading, title: 'Membaca berkas...', body: 'Kolom dan isi berkas dibaca dulu; belum ada yang disimpan.'),
                if (file != null && _busy && pv != null) const StateCard(kind: StateKind.loading, title: 'Memproses berkas...', body: 'Belum ada yang tersimpan sampai server mengonfirmasi.'),
                if (_err != null) ...[const SizedBox(height: 8), StateCard(kind: StateKind.failed, title: 'Penyimpanan dibatalkan', body: _err!)],
                if (pv != null) (_isDataset ? DatasetAnalysisView(pv) : _previewView(pv)),
              ]),
            ),
            Padding(
              padding: const EdgeInsets.fromLTRB(Tok.s20, 0, Tok.s20, Tok.s20),
              child: Column(children: [
                if (pv == null) ...[
                  if (file == null) PrimaryButton('Periksa dulu', busy: _busy, onPressed: _check),
                  if (file != null && !_busy) SecondaryButton('Tutup', onPressed: widget.onClose),
                ] else ...[
                  PrimaryButton(_isDataset ? 'Simpan dataset' : 'Simpan $acc baris', busy: _busy, onPressed: acc == 0 ? null : _save),
                  const SizedBox(height: 8),
                  SecondaryButton(file != null ? 'Batal' : 'Ubah isi', onPressed: file != null ? widget.onClose : _reset),
                ],
              ]),
            ),
          ]),
        ),
      ),
    );
  }
}
