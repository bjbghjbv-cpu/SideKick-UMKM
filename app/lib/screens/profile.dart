import 'dart:async';

import 'package:material_ui/material_ui.dart';

import '../core/api.dart';
import '../core/app_state.dart';
import '../core/models.dart';
import '../core/nav.dart';
import '../core/theme.dart';
import '../ui/mascot.dart';
import '../ui/widgets.dart';
import 'analysis.dart';
import 'connect.dart';

const industries = ['F&B', 'Ritel/D2C', 'Software/SaaS'];
const stageIdea = 'Prarilis', stageSold = 'Sudah dijual';

/// "45.000" / "45000,50" / "Rp 45000" -> "45000" / "45000.50"; null when not a number.
String? parsePrice(String raw) {
  var s = raw.replaceAll(RegExp(r'[Rr][Pp]|\s'), '');
  if (RegExp(r'^-?\d{1,3}(\.\d{3})+(,\d+)?$').hasMatch(s)) {
    s = s.replaceAll('.', '').replaceAll(',', '.');
  } else {
    s = s.replaceAll(',', '.');
  }
  return RegExp(r'^-?\d+(\.\d+)?$').hasMatch(s) ? s : null;
}

/// 02.1 Profil produk. Create (product == null) or revise (creates the next version).
class ProfileScreen extends StatefulWidget {
  const ProfileScreen({super.key, required this.stage, this.product, this.prefill, this.thenAnalyse = false, this.versionNo, this.edit = false});

  /// Version whose content fills the form (default: latest). Revise starts the next version from it.
  final int? versionNo;

  /// Edit this version in place (PATCH): same id and number, no new version.
  final bool edit;

  /// Revise path from 02.5: after saving the new version, go to its analysis (02.2).
  final bool thenAnalyse;
  final String stage;
  final Product? product;

  /// Input to keep when reopening an already-saved product for revision (idempotency_mismatch).
  final Map<String, dynamic>? prefill;
  @override
  State<ProfileScreen> createState() => _ProfileScreenState();
}

class _ProfileScreenState extends State<ProfileScreen> {
  final _name = TextEditingController(),
      _desc = TextEditingController(),
      _price = TextEditingController(),
      _unit = TextEditingController(),
      _target = TextEditingController(),
      _region = TextEditingController(),
      _variant = TextEditingController();
  String? _industry;
  final List<Variant> _variants = [];
  Map<String, String> _err = {};
  String? _banner, _bannerLabel;
  VoidCallback? _bannerAct;
  bool _bannerError = true, _busy = false, _restored = false, _dirty = false, _saved = false;
  Map? _staleDraft; // draft whose base version differs from the latest: the user chooses
  String _idemKey = newIdempotencyKey();
  int? _baseVersion;
  Timer? _timer;
  late final AppState _app;
  late final String _stage;

  bool get _editing => widget.product != null;
  bool get _patching => widget.edit && _editing;
  ProductVersion? _src; // the version whose content is on screen; null while an older one is still loading
  bool _srcFailed = false;
  int? _nextNo; // number the next revision will get; refreshed when the latest version is reloaded

  @override
  void initState() {
    super.initState();
    _app = AppScope.read(context);
    _stage = widget.stage;
    final p = widget.product;
    _baseVersion = p?.latest.versionNo;
    _nextNo = p?.nextVersionNo;
    if (p != null) {
      final no = widget.versionNo ?? p.latest.versionNo;
      if (no == p.latest.versionNo) {
        _src = p.latest;
        _fill(p.latest);
      } else {
        _loadSource(no);
      }
    }
    if (_patching) {
      // in-place edit: no autosaved draft (a draft belongs to the revise path)
    } else if (widget.prefill != null) {
      _apply(widget.prefill!);
      _dirty = true;
      _banner = 'Isianmu tadi dipertahankan. Menyimpan akan membuat versi $_nextNo.';
      _bannerError = false;
    } else if (!_editing || _src != null) {
      _loadDraft();
    }
  }

  Future<void> _loadSource(int no) async {
    setState(() => _srcFailed = false);
    try {
      final v = ProductVersion.fromJson(await _app.api.get('/businesses/${_app.business!.id}/products/${widget.product!.id}/versions/$no') as Map<String, dynamic>);
      if (!mounted) return;
      setState(() {
        _src = v;
        _fill(v);
      });
    } on NetworkFailure {
      if (mounted) setState(() => _srcFailed = true);
    } on ApiException {
      if (mounted) setState(() => _srcFailed = true);
    }
  }

  void _fill(ProductVersion v) {
    _name.text = v.name;
    _desc.text = v.description;
    _industry = v.industry;
    _price.text = v.price.replaceFirst(RegExp(r'\.00$'), '');
    _unit.text = v.unit;
    _target.text = v.target;
    _region.text = v.region ?? '';
    _variants
      ..clear()
      ..addAll(v.variants);
  }

  void _apply(Map d) {
    _name.text = '${d['name'] ?? ''}';
    _desc.text = '${d['description'] ?? ''}';
    _industry = industries.contains(d['industry']) ? d['industry'] : null;
    _price.text = '${d['price'] ?? ''}';
    _unit.text = '${d['unit'] ?? ''}';
    _target.text = '${d['target'] ?? ''}';
    _region.text = '${d['region'] ?? ''}';
    _variants
      ..clear()
      ..addAll([
        for (final v in (d['variants'] as List? ?? const []))
          if (v is Map) Variant.fromJson(Map<String, dynamic>.from(v)) else Variant('$v'),
      ]);
  }

  Future<void> _loadDraft() async {
    final b = _app.business!.id;
    try {
      final j = await _app.api.get(
        '/businesses/$b/product-draft',
        query: _editing ? {'product_id': widget.product!.id} : null,
      );
      final d = j['data'];
      if (!mounted || _dirty || d is! Map || d.isEmpty) return;
      final base = d['base_version'];
      if (_editing && base is int && base != widget.product!.latest.versionNo) {
        setState(() => _staleDraft = d);
        return;
      }
      setState(() {
        _apply(d);
        _restored = true;
      });
    } on NetworkFailure {
      // Draft is a convenience: the form still works without it.
    } on ApiException {
      // Same.
    }
  }

  Map<String, dynamic> get _draft => {
    'stage': _stage,
    'name': _name.text,
    'description': _desc.text,
    'industry': _industry,
    'price': _price.text,
    'unit': _unit.text,
    'target': _target.text,
    'region': _region.text,
    'variants': [for (final v in _variants) v.toJson()],
    if (_editing) 'base_version': _baseVersion else 'idempotency_key': _idemKey,
  };

  Future<void> _saveDraft() async {
    if (_patching || _saved || _staleDraft != null) return; // a late autosave must not resurrect a consumed draft
    try {
      await _app.api.put(
        '/businesses/${_app.business!.id}/product-draft',
        body: {'data': _draft},
        query: _editing ? {'product_id': widget.product!.id} : null,
      );
    } catch (_) {}
  }

  void _changed() {
    _dirty = true;
    if (_patching || _staleDraft != null) return; // keep the stored draft until the user chooses
    _timer?.cancel();
    _timer = Timer(const Duration(milliseconds: 800), _saveDraft);
  }

  @override
  void dispose() {
    if (_timer?.isActive == true) {
      _timer!.cancel();
      _saveDraft(); // flush last keystrokes when leaving
    }
    for (final c in [_name, _desc, _price, _unit, _target, _region, _variant]) {
      c.dispose();
    }
    super.dispose();
  }

  Map<String, String> _validate() {
    final e = <String, String>{};
    if (_name.text.trim().isEmpty) e['name'] = 'Wajib diisi';
    if (_desc.text.trim().isEmpty) e['description'] = 'Wajib diisi';
    if (_industry == null) e['industry'] = 'Pilih salah satu sektor';
    final pr = parsePrice(_price.text);
    if (_price.text.trim().isEmpty) {
      e['price'] = 'Wajib diisi';
    } else if (pr == null) {
      e['price'] = 'Harus berupa angka';
    } else if (pr.startsWith('-')) {
      e['price'] = 'Tidak boleh negatif';
    }
    if (_unit.text.trim().isEmpty) e['unit'] = 'Wajib diisi';
    if (_target.text.trim().isEmpty) e['target'] = 'Wajib diisi';
    return e;
  }

  Future<void> _submit() async {
    if (_busy) return; // double-click guard; the Idempotency-Key covers retries
    final e = _validate();
    setState(() {
      _err = e;
      _banner = e.isEmpty ? null : 'Periksa kembali isian yang ditandai.';
      _bannerError = true;
      _bannerAct = null;
    });
    if (e.isNotEmpty) return;
    if (_patching) return _submitPatch();
    setState(() => _busy = true);
    _timer?.cancel();
    final body = {
      'stage': _stage,
      'name': _name.text.trim(),
      'description': _desc.text.trim(),
      'industry': _industry,
      'price': parsePrice(_price.text),
      'currency': 'IDR',
      'unit': _unit.text.trim(),
      'target': _target.text.trim(),
      'region': _region.text.trim().isEmpty ? null : _region.text.trim(),
      'variants': [for (final v in _variants) v.toJson()],
    };
    final b = _app.business!.id;
    dynamic res;
    try {
      res = _editing
          ? await _app.api.put('/businesses/$b/products/${widget.product!.id}', body: {...body, 'base_version': _baseVersion})
          : await _app.api.post('/businesses/$b/products', body: body, headers: {'Idempotency-Key': _idemKey});
    } on NetworkFailure {
      _fail('Tidak dapat terhubung ke server. Isianmu masih ada di layar. Coba lagi.', retry: _submit);
      return;
    } on ApiException catch (ex) {
      // 5xx/timeouts are ambiguous (the server may have saved): keep the key. Only a definitive 4xx renews it.
      if (ex.status >= 400 && ex.status < 500 && ex.status != 408 && ex.code != 'idempotency_mismatch') {
        _idemKey = newIdempotencyKey();
      }
      if (ex.code == 'idempotency_mismatch') {
        final id = '${ex.extra['product_id']}';
        _fail('Produk sebelumnya sudah tersimpan dengan isian berbeda. Isianmu saat ini masih di layar; '
            'buka produk itu untuk menyimpannya sebagai revisi.',
            retry: () => _openSaved(id), label: 'Buka untuk revisi');
      } else if (ex.code == 'stale_version') {
        _fail(ex.message, retry: _reloadLatest, label: 'Muat versi terbaru');
      } else {
        _fail(ex.message, fields: ex.fieldErrors);
      }
      return;
    }
    // The server accepted the save. Everything below is secondary and must not look like a failed save.
    _saved = true;
    _dirty = false;
    var v = _nextNo ?? 1;
    if (res is Map && res['latest_version'] is Map) v = (res['latest_version']['version_no'] as num?)?.toInt() ?? v;
    try {
      await _app.refreshProducts(silent: true);
    } catch (_) {
      _app.productsFailed = true; // the list refreshes on the next visit
    }
    if (!mounted) return;
    final nav = Navigator.of(context);
    if (_editing) _app.invalidateProduct(widget.product!.id);
    if (_editing && widget.thenAnalyse) {
      _app.chooseVersion(widget.product!.id, v);
      nav.pushReplacement(MaterialPageRoute(builder: (_) => CompetitorScreen(productId: widget.product!.id, autoStart: true)));
    } else if (_editing) {
      _app.chooseVersion(widget.product!.id, v);
      nav.pop();
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text('Versi $v tersimpan. Versi sebelumnya tetap dapat dibuka.')),
      );
    } else {
      final sold = _stage == stageSold;
      if (!sold && res is Map) _app.selectProduct('${res['product_id']}');
      nav.popUntil((r) => r.isFirst);
      WidgetsBinding.instance.addPostFrameCallback(
        (_) => rootNavigatorKey.currentState?.push(
          MaterialPageRoute(builder: (_) => sold ? ConnectDataScreen(productId: '${(res as Map)['product_id']}') : const CompetitorScreen()),
        ),
      );
    }
  }

  /// Edit in place: only fields that really differ are sent. Nothing differs -> no request at all, nothing is invalidated.
  Future<void> _submitPatch() async {
    final v = _src!;
    final changes = <String, dynamic>{};
    if (_name.text.trim() != v.name) changes['name'] = _name.text.trim();
    if (_desc.text.trim() != v.description) changes['description'] = _desc.text.trim();
    if (_industry != v.industry) changes['industry'] = _industry;
    final np = parsePrice(_price.text), op = parsePrice(v.price);
    if (np != null && (op == null || num.parse(np) != num.parse(op))) changes['price'] = np;
    if (_unit.text.trim() != v.unit) changes['unit'] = _unit.text.trim();
    if (_target.text.trim() != v.target) changes['target'] = _target.text.trim();
    if (_region.text.trim() != (v.region ?? '')) changes['region'] = _region.text.trim(); // "" clears it
    final messenger = ScaffoldMessenger.of(context);
    if (changes.isEmpty) {
      Navigator.of(context).pop();
      messenger.showSnackBar(const SnackBar(content: Text('Tidak ada perubahan. Hasil uji yang berlaku tetap dipakai.')));
      return;
    }
    setState(() => _busy = true);
    final b = _app.business!.id, pid = widget.product!.id, no = v.versionNo;
    dynamic res;
    try {
      res = await _app.api.patch('/businesses/$b/products/$pid/versions/$no', body: changes);
    } on NetworkFailure {
      _fail('Tidak dapat terhubung ke server. Isianmu masih ada di layar. Coba lagi.', retry: _submit);
      return;
    } on ApiException catch (ex) {
      _fail(ex.message, fields: ex.fieldErrors);
      return;
    }
    _saved = true;
    try {
      await _app.refreshProducts(silent: true);
    } catch (_) {
      _app.productsFailed = true;
    }
    _app.invalidateProduct(pid); // controllers reload: no old content or result is shown as current
    _app.chooseVersion(pid, no);
    if (!mounted) return;
    final analysed = res is Map && res['analysed'] == true;
    Navigator.of(context).pop();
    messenger.showSnackBar(SnackBar(content: Text(
        'V$no diperbarui. Nomor versi tetap.${analysed ? ' Hasil analisis lama ditandai perlu diuji ulang.' : ''}')));
  }

  /// Reopens the product a previous attempt already saved, keeping what is on screen.
  Future<void> _openSaved(String id) async {
    final b = _app.business!.id;
    try {
      final p = Product.fromJson(await _app.api.get('/businesses/$b/products/$id'));
      try {
        await _app.refreshProducts(silent: true);
      } catch (_) {}
      if (!mounted) return;
      _saved = true;
      _timer?.cancel();
      final keep = {..._draft}..remove('idempotency_key');
      Navigator.of(context).pushReplacement(
          MaterialPageRoute(builder: (_) => ProfileScreen(stage: _stage, product: p, prefill: keep)));
    } on NetworkFailure {
      _fail('Tidak dapat terhubung ke server. Coba lagi.', retry: () => _openSaved(id), label: 'Coba lagi');
    } on ApiException catch (ex) {
      _fail(ex.message);
    }
  }

  void _fail(String msg, {Map<String, String> fields = const {}, VoidCallback? retry, String? label}) {
    if (!mounted) return;
    setState(() {
      _busy = false;
      _banner = msg;
      _bannerError = true;
      _bannerAct = retry;
      _bannerLabel = label ?? 'Coba lagi';
      _err = fields;
    });
  }

  Future<void> _reloadLatest() async {
    final b = _app.business!.id;
    try {
      final j = await _app.api.get('/businesses/$b/products/${widget.product!.id}');
      if (!mounted) return;
      final p = Product.fromJson(j);
      setState(() {
        _fill(p.latest);
        _src = p.latest;
        _nextNo = p.nextVersionNo;
        _baseVersion = p.latest.versionNo;
        _banner = 'Versi terbaru (v${p.latest.versionNo}) dimuat. Isianmu sebelumnya diganti; ubah lagi bila perlu.';
        _bannerError = false;
        _bannerAct = null;
        _err = {};
      });
    } on NetworkFailure {
      _fail('Tidak dapat terhubung ke server. Coba lagi.', retry: _reloadLatest, label: 'Muat versi terbaru');
    } on ApiException catch (ex) {
      _fail(ex.message);
    }
  }

  void _addVariant() {
    final v = _variant.text.trim();
    if (v.isEmpty || _variants.any((x) => x.name == v) || _variants.length >= 20) return;
    setState(() {
      _variants.add(Variant(v));
      _variant.clear();
    });
    _changed();
  }

  @override
  Widget build(BuildContext context) {
    final idea = _stage == stageIdea;
    final srcNo = _src?.versionNo ?? widget.versionNo ?? widget.product?.latest.versionNo ?? 1;
    final nextNo = _nextNo ?? 1;
    final title = _patching ? 'Edit Versi V$srcNo' : _editing ? 'Revisi Produk' : (idea ? 'Uji Ide Produk' : 'Profil Produk Terjual');
    final subtitle = _patching
        ? 'Versi $srcNo tetap satu versi · ${widget.product!.latest.name}'
        : _editing
        ? 'Menyimpan akan membuat versi $nextNo · ${widget.product!.latest.name}'
        : (idea
              ? 'Langkah 1 dari 4 · Profil Produk'
              : 'Profil Produk · $_stage');
    final variantErr = _err.entries
        .where((e) => e.key.startsWith('variants'))
        .map((e) => e.value)
        .firstOrNull;
    if (_editing && _src == null) {
      return ScreenFrame(
          title: title,
          subtitle: subtitle,
          child: Center(
              child: _srcFailed
                  ? Padding(padding: const EdgeInsets.all(Tok.s20), child: Notice('Isi versi $srcNo belum dapat dimuat.', action: () => _loadSource(srcNo), actionLabel: 'Muat ulang'))
                  : const CircularProgressIndicator()));
    }
    return ScreenFrame(
      title: title,
      subtitle: subtitle,
      child: ListView(
        padding: const EdgeInsets.fromLTRB(Tok.s20, Tok.s12, Tok.s20, Tok.s24),
        children: [
          if (idea && !_editing) ...[
            Row(
              children: List.generate(
                4,
                (i) => Expanded(
                  child: Container(
                    height: 6,
                    margin: EdgeInsets.only(right: i < 3 ? 6 : 0),
                    decoration: BoxDecoration(
                      color: i == 0 ? Tok.green : Tok.surface2,
                      borderRadius: BorderRadius.circular(3),
                    ),
                  ),
                ),
              ),
            ),
            const SizedBox(height: Tok.s12),
          ],
          if (_editing) ...[
            Notice(
                _patching
                    ? 'Menyimpan perubahan pada V$srcNo (nomor versi tetap; hasil analisis lama ditandai perlu diuji ulang).'
                    : 'Membuat versi baru V$nextNo dari V$srcNo (V$srcNo tetap tersimpan dan bisa dibandingkan).',
                error: false),
            const SizedBox(height: Tok.s12),
          ],
          if (_restored) ...[
            const Notice(
              'Draf terakhir dipulihkan. Periksa lalu lanjutkan.',
              error: false,
            ),
            const SizedBox(height: Tok.s12),
          ],
          if (_staleDraft != null) ...[
            Notice(
              'Draf ini dibuat dari versi ${_staleDraft!['base_version']}, sedangkan versi terbaru adalah v${widget.product!.latest.versionNo}. '
              'Formulir menampilkan versi terbaru. Pilih yang dipakai.',
              error: false,
            ),
            const SizedBox(height: Tok.s8),
            Row(children: [
              Expanded(
                  child: SecondaryButton('Pakai draf',
                      onPressed: () => setState(() {
                            _apply(_staleDraft!);
                            _staleDraft = null;
                            _restored = true;
                          }))),
              const SizedBox(width: Tok.s8),
              Expanded(child: SecondaryButton('Pakai versi terbaru', onPressed: () => setState(() => _staleDraft = null))),
            ]),
            const SizedBox(height: Tok.s12),
          ],
          if (_banner != null) ...[
            Notice(_banner!, error: _bannerError, action: _bannerAct, actionLabel: _bannerLabel),
            const SizedBox(height: Tok.s12),
          ],
          LabeledField(
            label: 'Nama produk',
            controller: _name,
            hint: 'Nama produk',
            error: _err['name'],
            onChanged: (_) => _changed(),
            fieldKey: const Key('f-name'),
          ),
          const SizedBox(height: Tok.s12),
          LabeledField(
            label: 'Deskripsi dan manfaat',
            controller: _desc,
            maxLines: 4,
            hint: 'Apa produknya dan manfaat bagi pembeli',
            error: _err['description'],
            onChanged: (_) => _changed(),
            fieldKey: const Key('f-desc'),
          ),
          const SizedBox(height: Tok.s16),
          Text('Sektor usaha', style: ts(13, FontWeight.w600, Tok.sub)),
          const SizedBox(height: 6),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              for (final i in industries)
                _ChoicePill(
                  label: i,
                  selected: _industry == i,
                  onTap: () {
                    setState(() => _industry = i);
                    _changed();
                  },
                ),
            ],
          ),
          if (_err['industry'] != null)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Text(
                _err['industry']!,
                style: ts(12, FontWeight.w500, Tok.error),
              ),
            ),
          const SizedBox(height: Tok.s16),
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(
                flex: 5,
                child: LabeledField(
                  label: 'Harga (Rp)',
                  controller: _price,
                  keyboard: TextInputType.text,
                  hint: 'Contoh: 45000',
                  error: _err['price'],
                  onChanged: (_) => _changed(),
                  fieldKey: const Key('f-price'),
                ),
              ),
              const SizedBox(width: 10),
              Expanded(
                flex: 5,
                child: LabeledField(
                  label: 'Satuan / periode',
                  controller: _unit,
                  hint: 'per buah, per bulan',
                  error: _err['unit'],
                  onChanged: (_) => _changed(),
                  fieldKey: const Key('f-unit'),
                ),
              ),
            ],
          ),
          const SizedBox(height: Tok.s12),
          LabeledField(
            label: 'Target pembeli',
            controller: _target,
            maxLines: 2,
            hint: 'Siapa yang akan membeli',
            error: _err['target'],
            onChanged: (_) => _changed(),
            fieldKey: const Key('f-target'),
          ),
          const SizedBox(height: Tok.s12),
          LabeledField(
            label: 'Wilayah pasar (opsional)',
            controller: _region,
            hint: 'Mis. Bandung, atau Indonesia, UMKM warung',
            helper: 'Membantu mencari pesaing di wilayah yang sama.',
            onChanged: (_) => _changed(),
            fieldKey: const Key('f-region'),
          ),
          const SizedBox(height: Tok.s16),
          if (!_patching) ..._variantSection(variantErr),
          const SizedBox(height: Tok.s20),
          Container(
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: Tok.mint,
              border: Border.all(color: Tok.mintLine),
              borderRadius: BorderRadius.circular(Tok.rCard),
            ),
            child: Row(
              children: [
                Mascot(
                  size: 52,
                  idlePose: 'gembira',
                  state: _busy ? MascotState.thinking : MascotState.idle,
                ),
                const SizedBox(width: 12),
                Expanded(
                  child: Text(
                    _busy
                        ? 'Menyimpan profil produk...'
                        : 'Profil ini menjadi dasar analisis semua agen.',
                    style: ts(13, FontWeight.w500),
                  ),
                ),
              ],
            ),
          ),
          const SizedBox(height: Tok.s16),
          PrimaryButton(
            _patching
                ? 'Simpan perubahan pada V$srcNo'
                : _editing
                ? 'Simpan sebagai versi $nextNo'
                : (idea ? 'Simpan dan Lanjut' : 'Simpan Profil'),
            onPressed: _submit,
            busy: _busy,
          ),
        ],
      ),
    );
  }

  List<Widget> _variantSection(String? variantErr) => [
          Text('Varian (opsional)', style: ts(13, FontWeight.w600, Tok.sub)),
          const SizedBox(height: 6),
          Row(
            children: [
              Expanded(
                child: TextField(
                  controller: _variant,
                  style: ts(14, FontWeight.w400),
                  textInputAction: TextInputAction.done,
                  onSubmitted: (_) => _addVariant(),
                  decoration: const InputDecoration(hintText: 'Nama varian'),
                ),
              ),
              const SizedBox(width: 8),
              SizedBox(
                height: 48,
                child: OutlinedButton(
                  onPressed: _addVariant,
                  child: const Text('Tambah'),
                ),
              ),
            ],
          ),
          if (variantErr != null)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Text(
                variantErr,
                style: ts(12, FontWeight.w500, Tok.error),
              ),
            ),
          if (_variants.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: Wrap(
                spacing: 8,
                runSpacing: 4,
                children: [
                  for (final v in _variants)
                    InputChip(
                      label: Text(v.name),
                      deleteButtonTooltipMessage: 'Hapus varian ${v.name}',
                      onDeleted: () {
                        setState(() => _variants.remove(v));
                        _changed();
                      },
                    ),
                ],
              ),
            ),
      ];
}

class _ChoicePill extends StatelessWidget {
  const _ChoicePill({
    required this.label,
    required this.selected,
    required this.onTap,
  });
  final String label;
  final bool selected;
  final VoidCallback onTap;
  @override
  Widget build(BuildContext context) => Semantics(
    button: true,
    selected: selected,
    child: Material(
      color: selected ? Tok.mint : Tok.white,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(Tok.rInput),
        side: BorderSide(color: selected ? Tok.greenText : Tok.inputLine, width: selected ? 2 : 1),
      ),
      child: InkWell(
        borderRadius: BorderRadius.circular(Tok.rInput),
        onTap: onTap,
        focusColor: Tok.focus.withValues(alpha: .25),
        child: SizedBox(
          height: 48,
          child: Center(
            widthFactor: 1,
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 16),
              child: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  if (selected)
                    const Padding(
                      padding: EdgeInsets.only(right: 6),
                      child: Icon(Icons.check, size: 16, color: Tok.greenText),
                    ),
                  Text(
                    label,
                    style: ts(
                      14,
                      FontWeight.w600,
                      Tok.ink,
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    ),
  );
}
