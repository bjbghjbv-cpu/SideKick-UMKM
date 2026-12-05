import 'package:material_ui/material_ui.dart';

import '../core/analysis.dart' show Json;
import '../core/app_state.dart';
import '../core/models.dart';
import '../core/ops.dart';
import '../core/theme.dart';
import '../ui/widgets.dart';
import 'connect.dart';

/// "2000" / "2.000" / "Rp 2.000" -> (2000, null). Anything else -> (null, short Indonesian error). The API takes whole rupiah.
(int?, String?) parseIncrease(String raw) {
  final t = raw.trim().replaceFirst(RegExp(r'^Rp\s*', caseSensitive: false), '');
  if (t.isEmpty) return (null, 'Isi kenaikan harga per unit.');
  if (t.startsWith('-')) return (null, 'Kenaikan harga tidak boleh negatif.');
  if (!RegExp(r'^(\d+|\d{1,3}(\.\d{3})+)$').hasMatch(t)) return (null, 'Masukkan angka rupiah utuh, mis. 2000 atau 2.000.');
  final v = int.tryParse(t.replaceAll('.', ''));
  if (v == null || v > 1000000000) return (null, 'Angka terlalu besar.');
  return (v, null);
}

/// 03.4 Simulasi Harga (What-If), F12 revisi: ONE input (kenaikan harga per unit). Every figure comes from
/// POST ops/whatif/price-increase; this screen only collects the increase and shows the 7-day comparison.
class WhatIfTab extends StatefulWidget {
  const WhatIfTab({super.key, required this.product});
  final Product product;
  @override
  State<WhatIfTab> createState() => _WhatIfTabState();
}

class _WhatIfTabState extends State<WhatIfTab> {
  OpsCtl? _ctl;
  final _inc = TextEditingController();
  String? _error;
  bool _basis = false;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (_ctl == null) {
      _ctl = opsCtl(AppScope.of(context), widget.product.id)..addListener(_rebuild);
      _inc.addListener(_rebuild); // the live "Harga baru" label follows the typing
      if (_ctl!.sales == null) WidgetsBinding.instance.addPostFrameCallback((_) => _ctl?.load()); // variants come with the sales payload
    }
  }

  void _rebuild() {
    if (mounted) setState(() {});
  }

  @override
  void dispose() {
    _ctl?.removeListener(_rebuild);
    _inc.dispose();
    super.dispose();
  }

  /// Active price of the selected variant (its own price when set), else the product's. Display only.
  (String, String) get _active {
    final v = widget.product.latest;
    final id = _ctl!.variant;
    if (id != null) {
      final name = [for (final x in (_ctl!.sales?['variants'] as List? ?? const [])) if ('${(x as Map)['variant_id']}' == id) '${x['name']}'];
      final hit = v.variants.where((x) => name.isNotEmpty && x.name.toLowerCase() == name.first.toLowerCase()).toList();
      if (hit.isNotEmpty) return (hit.first.price ?? v.price, hit.first.unit ?? v.unit);
    }
    return (v.price, v.unit);
  }

  int get _activeInt => double.parse(_active.$1).round();

  Future<void> _run() async {
    final (v, err) = parseIncrease(_inc.text);
    setState(() => _error = err);
    if (v != null) await _ctl!.simulate(v);
  }

  Future<void> _dataset() async {
    await Navigator.of(context).push(MaterialPageRoute<void>(builder: (_) => ConnectDataScreen(productId: widget.product.id)));
    if (!mounted) return;
    final v = _ctl!.impactIncrease;
    if (v != null) await _ctl!.simulate(v); // the dataset may have been added: recalculate for the same increase
  }

  Widget _chip(String t, bool on, VoidCallback f) => Semantics(
        button: true,
        selected: on,
        child: ConstrainedBox(
          constraints: const BoxConstraints(minHeight: 48),
          child: OutlinedButton(
            style: buttonStyle(filled: false).copyWith(
              backgroundColor: WidgetStatePropertyAll(on ? Tok.ink : Tok.white),
              foregroundColor: WidgetStatePropertyAll(on ? Tok.white : Tok.ink),
            ),
            onPressed: f,
            child: Text(t),
          ),
        ),
      );

  @override
  Widget build(BuildContext context) {
    final ctl = _ctl!;
    final (price, unitRaw) = _active;
    final unit = unitName(unitRaw);
    final (v, liveErr) = parseIncrease(_inc.text);
    final variants = [for (final x in (ctl.sales?['variants'] as List? ?? const [])) x as Json];
    final res = ctl.impact;
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Semantics(header: true, child: Text('Simulasi harga (What-If)', style: ts(16, FontWeight.w700))),
      const SizedBox(height: 8),
      Wrap(spacing: 8, runSpacing: 4, children: [Pill('Harga aktif: ${rupiah(price)} per $unit', dark: true), const Pill('Asumsi pemilik')]),
      const SizedBox(height: 12),
      if (variants.isNotEmpty) ...[
        Wrap(spacing: 8, runSpacing: 8, children: [
          _chip('Tanpa varian', ctl.variant == null, () => ctl.setVariant(null)),
          for (final x in variants) _chip('${x['name']}', ctl.variant == x['variant_id'], () => ctl.setVariant('${x['variant_id']}')),
        ]),
        const SizedBox(height: 12),
      ],
      SoftCard(key: const Key('whatif-form'), child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        LabeledField(
          label: 'Kenaikan harga per unit (Rp)',
          controller: _inc,
          keyboard: TextInputType.number,
          fieldKey: const ValueKey('f-increase'),
          action: TextInputAction.done,
          onSubmitted: _run,
          error: _error,
          helper: 'Isi satu angka, mis. 2000. Rp0 berarti harga tidak berubah.',
        ),
        const SizedBox(height: 8),
        if (v != null && liveErr == null)
          Semantics(liveRegion: true, child: Text('Harga baru ${rupiah('${_activeInt + v}')} per $unit', key: const Key('live-new-price'), style: ts(15, FontWeight.w700))),
        const SizedBox(height: 12),
        PrimaryButton('Simulasikan kenaikan harga', onPressed: _run, busy: ctl.impacting),
      ])),
      if (ctl.impactError != null) ...[const SizedBox(height: 8), Notice(ctl.impactError!)],
      if (res != null) ...[
        const SizedBox(height: 16),
        if (ctl.impactIncrease != v) Padding(padding: const EdgeInsets.only(bottom: 8), child: Notice('Angka di bawah untuk kenaikan ${rupiah('${ctl.impactIncrease}')}. Tekan Simulasikan lagi untuk angka terbaru.', error: false)),
        _Result(res: res, unit: unit, basisOpen: _basis, onBasis: () => setState(() => _basis = !_basis), onDataset: _dataset),
        const SizedBox(height: 12),
        if (res['forecast']['available'] == true) _explain(ctl, res),
      ],
    ]);
  }

  Widget _explain(OpsCtl ctl, Json res) {
    if (!(AppScope.of(context).business?.isPro ?? false)) {
      return const ProLock(feature: 'Penjelasan AI untuk simulasi harga', stays: 'Angka hasil hitung tetap tampil lengkap.');
    }
    final inc = ctl.impactIncrease ?? 0;
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      SecondaryButton(ctl.explaining ? 'Menyusun penjelasan...' : 'Jelaskan dengan AI', onPressed: ctl.explaining ? null : () => ctl.explain(inc)),
      if (ctl.explanation != null) Padding(padding: const EdgeInsets.only(top: 8), child: SoftCard(key: const Key('ai-explanation'), tint: true, child: Text(ctl.explanation!, style: ts(14, FontWeight.w500)))),
      if (ctl.explanation == null && ctl.explainReason != null)
        Padding(padding: const EdgeInsets.only(top: 8), child: Notice('Penjelasan AI belum tersedia: ${ctl.explainReason} Angka di atas tetap berlaku.', error: false)),
    ]);
  }
}

class _Result extends StatelessWidget {
  const _Result({required this.res, required this.unit, required this.basisOpen, required this.onBasis, required this.onDataset});
  final Json res;
  final String unit;
  final bool basisOpen;
  final VoidCallback onBasis, onDataset;

  static String _u(Object? v) => v == null ? '—' : '${fmtQty('$v')} unit';

  @override
  Widget build(BuildContext context) {
    final fc = res['forecast'] as Json;
    final old = res['old'] as Json?, nw = res['new'] as Json?, delta = res['delta'] as Json?;
    final cost = res['cost'] as Json, sens = res['sensitivity'] as Json?;
    final metric = res['metric'];
    final period = fc['period'] as Map?;
    Widget head = Semantics(header: true, child: Text('Dampak dalam 7 hari', style: ts(16, FontWeight.w700)));
    if (fc['available'] != true) {
      return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        head,
        const SizedBox(height: 8),
        Text('Harga sekarang ${rupiah('${res['price_old']}')} menjadi ${rupiah('${res['price_new']}')} per $unit.', style: ts(14, FontWeight.w600)),
        const SizedBox(height: 8),
        Notice('Dampak 7 hari belum dapat dihitung. ${fc['reason'] ?? ''}'.trim()),
      ]);
    }
    final profitLabel = metric == 'kontribusi' ? 'Estimasi laba (sebelum biaya tetap)' : 'Omzet';
    final key = metric == 'kontribusi' ? 'contribution' : 'revenue';
    final range = nw?['units_range'] as List?;
    final pct = delta?['units_pct'];
    Widget kv(String k, String a, String b) => Padding(
          padding: const EdgeInsets.only(bottom: 8),
          child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Expanded(flex: 5, child: Text(k, style: ts(12, FontWeight.w500, Tok.sub))),
            Expanded(flex: 4, child: Text(a, style: ts(14, FontWeight.w600))),
            Expanded(flex: 4, child: Text(b, style: ts(14, FontWeight.w600))),
          ]),
        );
    final changeUnits = delta?['units'] == null
        ? '—'
        : '${(delta!['units'] as num) > 0 ? '+' : ''}${fmtQty('${delta['units']}')} unit${pct == null ? '' : ' (${('$pct').startsWith('-') ? '' : '+'}${fmtQty(pct)}%)'}';
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      head,
      if (period != null) Text('${fmtDate(period['from'])} – ${fmtDate(period['to'])} · prakiraan yang sama dengan Prediksi Permintaan', style: ts(12, FontWeight.w400, Tok.sub)),
      const SizedBox(height: 8),
      SoftCard(key: const Key('impact-card'), padding: const EdgeInsets.all(Tok.s16), child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(children: [
          const Expanded(flex: 5, child: SizedBox()),
          Expanded(flex: 4, child: Text('Harga sekarang', style: ts(12, FontWeight.w700))),
          Expanded(flex: 4, child: Text('Harga baru', style: ts(12, FontWeight.w700))),
        ]),
        const SizedBox(height: 8),
        kv('Harga per $unit', rupiah('${res['price_old']}'), rupiah('${res['price_new']}')),
        kv('Perkiraan unit terjual', _u(old?['units']), nw?['units'] == null ? 'Belum bisa diperkirakan' : '${_u(nw!['units'])}${range == null ? '' : '\nrentang ${fmtQty('${range[0]}')}–${fmtQty('${range[1]}')}'}'),
        kv('Perubahan unit', '—', changeUnits),
        kv(profitLabel, old?[key] == null ? '—' : rpSigned(old![key]), nw?[key] == null ? '—' : rpSigned(nw![key])),
        if (delta?[key] != null) Text('Selisih ${rpSigned(delta![key])}', style: ts(12, FontWeight.w600, Tok.sub)),
      ])),
      if (res['sentence'] != null) ...[
        const SizedBox(height: 8),
        SoftCard(key: const Key('tradeoff'), tint: true, child: Text('${res['sentence']}', style: ts(14, FontWeight.w600))),
      ],
      if (cost['known'] == true && cost['note'] != null) Padding(key: const Key('cost-note'), padding: const EdgeInsets.only(top: 8), child: Text('Biaya per unit ${rupiah('${cost['value']}')}. ${cost['note']}', style: ts(12, FontWeight.w500, Tok.sub))),
      if (sens != null && sens['status'] == 'belum_cukup' && sens['reason'] != null) Padding(padding: const EdgeInsets.only(top: 8), child: Text('Alasan belum ada perkiraan unit: ${sens['reason']}', style: ts(12, FontWeight.w500, Tok.sub))),
      if (res['range_note'] != null) Padding(padding: const EdgeInsets.only(top: 8), child: Notice('${res['range_note']}', error: false)),
      if (cost['known'] != true) ...[
        const SizedBox(height: 8),
        Notice('Biaya per unit belum diketahui, jadi yang dihitung omzet, bukan laba. ${cost['reason'] ?? ''}'.trim(), error: false, action: onDataset, actionLabel: 'Lengkapi Dataset Usaha'),
      ],
      LinkButton(basisOpen ? 'Sembunyikan dasar perhitungan' : 'Dasar perhitungan', onPressed: onBasis, align: Alignment.centerLeft),
      if (basisOpen) _basis(fc, cost, sens),
    ]);
  }

  Widget _basis(Json fc, Json cost, Json? sens) {
    final src = cost['source'] as Map?;
    final h = sens?['holdout'] as Map?;
    final lines = <String>[
      'Sumber: ${res['basis']?['origin'] ?? 'Data Aktual'}. Biaya tetap: ${(res['fixed_cost'] as Map)['known'] == true ? rupiah('${(res['fixed_cost'] as Map)['value']}') : '${(res['fixed_cost'] as Map)['reason']}'}',
      'Prakiraan 7 hari: data penjualan sampai ${fmtDate(fc['cutoff'])}, ${fc['eligible_days']} hari lengkap berurutan sejak ${fmtDate(fc['run_start'])}. Metode: ${fc['method']}.',
      cost['known'] == true
          ? 'Biaya per unit ${rupiah('${cost['value']}')} dari Dataset Usaha. ${cost['note'] ?? 'Baris ${src?['row']}${src?['dataset'] == null ? '' : ' di "${src!['dataset']}"'}.'} Kolom laba dan margin tidak dipakai.'
          : 'Biaya per unit: belum ada. ${cost['reason'] ?? ''}',
      if (sens != null && sens['status'] == 'dipakai')
        'Sensitivitas harga dari riwayat produk ini: ${sens['method']}; ${sens['n_days']} hari terjual berharga (${sens['excluded_zero_days']} hari nol dikecualikan); '
            'β ${(sens['beta'] as num).toStringAsFixed(2)}, rentang 90% ${(sens['ci90'] as List).map((e) => (e as num).toStringAsFixed(2)).join(' sampai ')}; '
            'uji ${h?['n']} hari terakhir: galat model ${(h?['mae_model'] as num).toStringAsFixed(1)} vs pola tanpa harga ${(h?['mae_baseline'] as num).toStringAsFixed(1)} unit/hari.'
      else
        'Sensitivitas harga: belum dipakai. ${sens?['reason'] ?? ''}${sens?['n_days'] == null ? '' : ' (${sens!['n_days']} hari terjual berharga, ${sens['excluded_zero_days']} hari nol dikecualikan)'}',
    ];
    return Padding(
      key: const Key('basis'),
      padding: const EdgeInsets.only(top: 4),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [for (final l in lines) Padding(padding: const EdgeInsets.only(bottom: 6), child: Text(l, style: ts(12, FontWeight.w400, Tok.sub)))]),
    );
  }
}
