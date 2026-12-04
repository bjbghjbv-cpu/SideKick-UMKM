import 'package:material_ui/material_ui.dart';

import '../core/analysis.dart' show Json;
import '../core/app_state.dart';
import '../core/models.dart';
import '../core/ops.dart';
import '../core/review.dart';
import '../core/theme.dart';
import '../ui/labels.dart';
import '../ui/widgets.dart';
import 'chat.dart';
import 'interp.dart';

const _dirs = ['Tetap', 'Naik', 'Turun'];

/// 03.4 Simulasi Harga (What-If), F12. Every figure comes from POST ops/whatif/calculate; this screen only collects
/// assumptions and shows profit LEVEL (laba B) apart from profit CHANGE (B dibanding A).
class WhatIfTab extends StatefulWidget {
  const WhatIfTab({super.key, required this.product});
  final Product product;
  @override
  State<WhatIfTab> createState() => _WhatIfTabState();
}

class _WhatIfTabState extends State<WhatIfTab> {
  OpsCtl? _ctl;
  int _dir = 0;
  final _bPrice = TextEditingController(), _aUnits = TextEditingController(), _bUnits = TextEditingController();
  final _vc = TextEditingController(), _fc = TextEditingController(), _period = TextEditingController(text: 'bulan');
  Map<String, String> _local = {};
  String? _reviseId, _savedSig; // _savedSig: inputs already saved; Simpan stays off until they change

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (_ctl == null) {
      _ctl = opsCtl(AppScope.of(context), widget.product.id)..addListener(_rebuild);
      for (final c in [_bPrice, _aUnits, _bUnits, _vc, _fc]) {
        c.addListener(_rebuild); // the Simpan button depends on whether inputs changed since the last save
      }
      WidgetsBinding.instance.addPostFrameCallback((_) => _ctl?.loadScenarios());
    }
  }

  void _rebuild() {
    if (mounted) setState(() {});
  }

  @override
  void dispose() {
    _ctl?.removeListener(_rebuild);
    for (final c in [_bPrice, _aUnits, _bUnits, _vc, _fc, _period]) {
      c.dispose();
    }
    super.dispose();
  }

  Json? _body() {
    final err = <String, String>{};
    String? num(TextEditingController c, String key, String label, {bool required = false}) {
      final v = plainNumber(c.text);
      if (v == '!') {
        err[key] = '$label harus berupa angka.';
        return null;
      }
      if (v == null && required) err[key] = 'Isi $label.';
      if (v != null && double.parse(v) < 0) err[key] = '$label tidak boleh negatif.';
      return v;
    }

    final bp = _dir == 0 ? null : num(_bPrice, 'b.price', 'Harga B', required: true);
    final au = num(_aUnits, 'a.units', 'Volume A', required: true), bu = num(_bUnits, 'b.units', 'Volume B', required: true);
    final vc = num(_vc, 'variable_cost', 'Biaya variabel'), fc = num(_fc, 'fixed_cost', 'Biaya tetap');
    final period = _period.text.trim();
    if (period.isEmpty) err['period'] = 'Isi periode, mis. bulan.';
    setState(() => _local = err);
    if (err.isNotEmpty) return null;
    return {
      'direction': _dirs[_dir],
      'a': {'units': au},
      'b': {'price': ?bp, 'units': bu},
      'variable_cost': ?vc,
      'fixed_cost': ?fc,
      'period': period,
    };
  }

  Future<void> _calc() async {
    final b = _body();
    if (b != null) await _ctl!.calculate(b);
  }

  String _sig() => [_dir, ...[_bPrice, _aUnits, _bUnits, _vc, _fc, _period].map((c) => c.text.trim())].join('|');

  Future<void> _save() async {
    final sig = _sig();
    await _saveOnce();
    if (mounted && _ctl!.calcError == null) setState(() => _savedSig = sig);
  }

  Future<void> _saveOnce() async {
    final id = _reviseId;
    if (id == null) return _ctl!.save();
    final b = _body();
    if (b == null) return;
    await _ctl!.revise(id, {
      ...b,
      'variable_cost': b['variable_cost'],
      'fixed_cost': b['fixed_cost'],
      if (_dir == 0) 'b': {...(b['b'] as Map<String, dynamic>), 'price': _ctl!.openScenario?['active_price_now'] ?? widget.product.latest.price},
    });
    _reviseId = null;
  }

  /// Puts a saved scenario's own inputs into the fields; a revision from here starts from these numbers.
  void _load(Json s) {
    final i = (s['inputs'] as Map).cast<String, dynamic>();
    String t(Object? v) => v == null ? '' : '$v';
    setState(() {
      _reviseId = s['current'] == true ? '${s['scenario_id']}' : null;
      _dir = _dirs.indexOf('${s['direction']}').clamp(0, 2);
      _bPrice.text = _dir == 0 ? '' : t((i['b'] as Map?)?['price']);
      _aUnits.text = t((i['a'] as Map?)?['units']);
      _bUnits.text = t((i['b'] as Map?)?['units']);
      _vc.text = t(i['variable_cost']);
      _fc.text = t(i['fixed_cost']);
      _period.text = t(i['period']);
      _local = {};
      _savedSig = null;
    });
  }

  void _fill(Json s) {
    _load(s);
    _ctl!.calculate({
      'direction': _dirs[_dir],
      'a': {'units': _aUnits.text},
      'b': {if (_dir != 0) 'price': _bPrice.text, 'units': _bUnits.text},
      if (_vc.text.isNotEmpty) 'variable_cost': _vc.text,
      if (_fc.text.isNotEmpty) 'fixed_cost': _fc.text,
      'period': _period.text,
    });
  }

  void _consult(Json s) {
    final app = AppScope.read(context);
    final p = widget.product;
    app.consultFor(p, p.latest.versionNo).draft.text = 'Jelaskan skenario harga ${s['direction']} ini dan apa risikonya sebelum saya memutuskan.';
    Navigator.of(context).push(MaterialPageRoute<void>(builder: (_) => ChatScreen(productId: p.id, consult: true)));
  }

  String _err(String k) => _local[k] ?? _ctl!.calcFieldErrors[k] ?? '';

  @override
  Widget build(BuildContext context) {
    final ctl = _ctl!;
    final unit = unitName(widget.product.latest.unit);
    final period = _period.text.trim().isEmpty ? 'periode' : _period.text.trim();
    final open = ctl.openScenario;
    final active = '${open?['active_price_now'] ?? widget.product.latest.price}';
    final result = ctl.calc ?? (open?['result'] as Json?);
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Semantics(header: true, child: Text('Simulasi harga (What-If)', style: ts(16, FontWeight.w700))),
      const SizedBox(height: 8),
      Wrap(spacing: 8, runSpacing: 4, children: [Pill('Harga aktif: ${rupiah(active)}', dark: true), const Pill('Asumsi pemilik')]),
      const SizedBox(height: 12),
      SoftCard(key: const Key('whatif-form'), child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Text('Pilihan harga B', style: ts(14, FontWeight.w600)),
      const SizedBox(height: 6),
      Segments(labels: _dirs, index: _dir, onChanged: (i) => setState(() => _dir = i)),
      if (_err('direction').isNotEmpty) Padding(padding: const EdgeInsets.only(top: 6), child: Notice(_err('direction'))),
      const SizedBox(height: 12),
      LabeledField(label: 'Harga B (Rp)', controller: _bPrice, keyboard: TextInputType.number, fieldKey: const ValueKey('f-b-price'),
          error: _err('b.price').isEmpty ? null : _err('b.price'), helper: _dir == 0 ? 'Harga tetap: B memakai harga aktif.' : 'A selalu memakai harga aktif ${rupiah(active)}.'),
      const SizedBox(height: 12),
      LabeledField(label: 'Volume A ($unit per $period)', controller: _aUnits, keyboard: TextInputType.number, fieldKey: const ValueKey('f-a-units'), error: _err('a.units').isEmpty ? null : _err('a.units')),
      const SizedBox(height: 12),
      LabeledField(label: 'Volume B ($unit per $period)', controller: _bUnits, keyboard: TextInputType.number, fieldKey: const ValueKey('f-b-units'), error: _err('b.units').isEmpty ? null : _err('b.units')),
      const SizedBox(height: 12),
      LabeledField(label: 'Biaya variabel per $unit (opsional)', controller: _vc, keyboard: TextInputType.number, fieldKey: const ValueKey('f-vc'),
          error: _err('variable_cost').isEmpty ? null : _err('variable_cost'), helper: 'Kosong = belum diketahui, bukan 0.'),
      const SizedBox(height: 12),
      LabeledField(label: 'Biaya tetap per $period (opsional)', controller: _fc, keyboard: TextInputType.number, fieldKey: const ValueKey('f-fc'),
          error: _err('fixed_cost').isEmpty ? null : _err('fixed_cost'), helper: 'Kosong = laba belum dihitung.'),
      const SizedBox(height: 12),
      LabeledField(label: 'Periode', controller: _period, fieldKey: const ValueKey('f-period'), error: _err('period').isEmpty ? null : _err('period'), onChanged: (_) => setState(() {})),
      const SizedBox(height: 16),
      PrimaryButton('Hitung', onPressed: _calc, busy: ctl.calculating),
      ])),
      if (ctl.calcError != null && ctl.calcFieldErrors.isEmpty) ...[const SizedBox(height: 8), Notice(ctl.calcError!)],
      if (result != null) ...[
        const SizedBox(height: 16),
        _Result(r: result, unit: unit, period: period),
        const SizedBox(height: 12),
        if (ctl.calc != null && !(AppScope.of(context).business?.isPro ?? false))
          const ProLock(feature: 'Simpan skenario What-If', stays: 'Hasil hitungan di atas tetap tampil dan bisa diubah; skenario yang sudah tersimpan tetap terbaca.')
        else if (ctl.calc != null) ...[
          SecondaryButton(_reviseId == null ? 'Simpan skenario' : 'Simpan revisi', onPressed: ctl.saving || _sig() == _savedSig ? null : _save),
          if (_sig() == _savedSig) const Padding(padding: EdgeInsets.only(top: 6), child: Text('Hasil ini sudah tersimpan. Ubah angka untuk menyimpan lagi.')),
        ],
      ],
      if (open != null) ...[
        const SizedBox(height: 12),
        Notice('Skenario tersimpan${open['current'] == false ? ' (sudah digantikan)' : ''}. Harga aktif: ${rupiah('${open['active_price_now']}')} (tidak berubah). Skenario tidak mengubah harga produk.', error: false),
        const SizedBox(height: 8),
        InterpCard(ctl: ctl, kind: 'skenario', id: '${open['scenario_id']}', label: 'Tinjau', onConsult: () => _consult(open)),
        if (open['current'] == true) LinkButton('Ubah angka (revisi)', onPressed: () => _fill(open), align: Alignment.centerLeft),
      ],
      const SizedBox(height: Tok.s20),
      Semantics(header: true, child: Text('Skenario tersimpan', style: ts(15, FontWeight.w700))),
      const SizedBox(height: 8),
      if (ctl.scenarios.isEmpty) Text('Belum ada skenario tersimpan.', style: ts(13, FontWeight.w400, Tok.sub)),
      for (final s in ctl.scenarios) _row(s),
    ]);
  }

  Widget _row(Json s) {
    final r = s['result'] as Json;
    final b = r['b'] as Json;
    return SoftCard(margin: const EdgeInsets.only(bottom: 8), padding: const EdgeInsets.all(Tok.s12), child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text('Harga ${'${s['direction']}'.toLowerCase()} · B ${rupiah('${b['price']}')} · ${fmtQty(b['units'])} ${unitName('${r['unit']}')}', style: ts(14, FontWeight.w600)),
        Text(b['profit'] == null ? 'Laba belum dihitung' : 'Laba B ${rpSigned(b['profit'])}', style: ts(13, FontWeight.w400, Tok.sub)),
        const SizedBox(height: 4),
        Wrap(spacing: 8, runSpacing: 4, children: [
          Pill(s['current'] == true ? 'Terkini' : 'Digantikan', dark: s['current'] == true),
          if (s['active_price_changed'] == true) const Pill('Harga aktif berubah sejak itu'),
        ]),
        Align(alignment: Alignment.centerLeft, child: LinkButton('Buka', semanticLabel: 'Buka skenario ${s['direction']}', onPressed: () {
          _load(s);
          _ctl!.open(s);
        }, align: Alignment.centerLeft)),
      ]),
    );
  }
}

class _Result extends StatelessWidget {
  const _Result({required this.r, required this.unit, required this.period});
  final Json r;
  final String unit, period;

  @override
  Widget build(BuildContext context) {
    final a = r['a'] as Json, b = r['b'] as Json;
    final diff = r['profit_diff'] == null ? null : double.tryParse('${r['profit_diff']}');
    final status = r['b_status'] as String?;
    final badge = switch (status) {
      'untung' => (diff ?? 0) < 0 ? 'Masih untung' : 'Untung',
      'impas' => 'Impas',
      'rugi' => 'Rugi',
      _ => null,
    };
    final notes = [for (final n in (r['notes'] as List? ?? const [])) '$n'];
    final dr = r['drivers'] as Map?;
    Widget col(String title, Json s) => Expanded(
          child: SoftCard(padding: const EdgeInsets.all(Tok.s12), child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(title, style: ts(13, FontWeight.w700)),
              const SizedBox(height: 6),
              _kv('Harga', rupiah('${s['price']}')),
              _kv('Volume', '${fmtQty(s['units'])} $unit'),
              _kv('Pendapatan', rupiah('${s['revenue']}')),
              if (s['contribution'] != null) _kv('Margin', rpSigned(s['contribution'])),
              _kv('Laba', s['profit'] == null ? 'Belum dihitung' : rpSigned(s['profit'])),
            ]),
          ),
        );
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Row(crossAxisAlignment: CrossAxisAlignment.start, children: [col('Opsi A: harga aktif', a), const SizedBox(width: 8), col('Opsi B', b)]),
      const SizedBox(height: 12),
      SoftCard(padding: const EdgeInsets.all(Tok.s16), tint: true, child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text('Laba B (level)', style: ts(12, FontWeight.w600, Tok.sub)),
          Text(b['profit'] == null ? 'Laba belum dihitung: isi biaya variabel dan biaya tetap.' : '${rpSigned(b['profit'])} per $period', style: ts(18, FontWeight.w700)),
          if (badge != null) Padding(padding: const EdgeInsets.only(top: 4), child: Pill(badge, dark: status != 'rugi')),
          const SizedBox(height: 12),
          Text('Perubahan laba (B dibanding A)', style: ts(12, FontWeight.w600, Tok.sub)),
          Text(diff == null ? 'Belum bisa dibandingkan' : diff == 0 ? 'Laba tetap' : 'Laba ${diff < 0 ? 'turun' : 'naik'} ${rpSigned('${r['profit_diff']}'.replaceFirst('-', ''))}', style: ts(18, FontWeight.w700)),
          if (r['headline'] != null && '${r['headline']}'.isNotEmpty) Padding(padding: const EdgeInsets.only(top: 6), child: Text('${r['headline']}', style: ts(13, FontWeight.w500))),
        ]),
      ),
      for (final n in notes) Padding(padding: const EdgeInsets.only(top: 6), child: Text(n, style: ts(12, FontWeight.w500, Tok.sub))),
      if (dr != null && dr['price_effect'] != null)
        Padding(
          padding: const EdgeInsets.only(top: 6),
          child: Text('Pengaruh harga ${rpSigned(dr['price_effect'])}, pengaruh volume ${rpSigned(dr['volume_effect'])} (dasar ${dr['basis']}).', style: ts(12, FontWeight.w400, Tok.sub)),
        ),
    ]);
  }

  Widget _kv(String k, String v) => Padding(
        padding: const EdgeInsets.only(bottom: 4),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [Text(k, style: ts(11, FontWeight.w500, Tok.sub)), Text(v, style: ts(14, FontWeight.w600))]),
      );
}
