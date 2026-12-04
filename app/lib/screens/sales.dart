import 'package:material_ui/material_ui.dart';

import '../core/analysis.dart' show Json;
import '../core/app_state.dart';
import '../core/models.dart';
import '../core/ops.dart';
import '../core/theme.dart';
import '../ui/labels.dart';
import '../ui/trend_chart.dart';
import '../ui/widgets.dart';
import 'connect.dart';
import 'data_chat.dart';
import 'pos.dart';
import '../core/postrelease.dart';

/// 03.3 Prediksi Permintaan 7 Hari (F10): actual history plus the backend's T+1..T+7 forecast and its summary.
/// Every number comes from GET ops/sales; this page never calls the model (the explanation lives in the data chat).
class SalesTab extends StatefulWidget {
  const SalesTab({super.key, required this.product});
  final Product product;
  @override
  State<SalesTab> createState() => _SalesTabState();
}

class _SalesTabState extends State<SalesTab> {
  OpsCtl? _ctl;
  PostCtl? _post;
  bool _table = false, _detail = false;
  int _history = 14; // chart history length only; the forecast is always T+1..T+7
  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (_ctl == null) {
      final app = AppScope.of(context);
      _ctl = opsCtl(app, widget.product.id)..addListener(_rebuild);
      _post = postCtl(app, widget.product.id);
      WidgetsBinding.instance.addPostFrameCallback((_) {
        _ctl?.load();
        _post?.refreshPos();
      });
    }
  }

  void _rebuild() {
    if (mounted) setState(() {});
  }

  @override
  void dispose() {
    _ctl?.removeListener(_rebuild);
    super.dispose();
  }

  // the owner may have imported data there: reload when coming back, so the chart and forecast are never the stale ones
  Future<void> _connect() async {
    await Navigator.of(context).push(MaterialPageRoute<void>(builder: (_) => ConnectDataScreen(productId: widget.product.id)));
    if (mounted) _ctl?.load();
  }

  @override
  Widget build(BuildContext context) {
    final ctl = _ctl!;
    final s = ctl.sales;
    final app = AppScope.of(context);
    final origin = app.business?.isDemo == true ? 'Data Demo' : 'Data Aktual';
    if (s == null) {
      return ctl.loadError != null
          ? StateCard(kind: StateKind.failed, title: 'Data penjualan belum dapat dimuat', body: ctl.loadError!, action: ctl.load)
          : const StateCard(kind: StateKind.loading, title: 'Memuat data penjualan...');
    }
    final unit = unitName('${s['unit']}');
    final cal = [for (final d in (s['calendar'] as List)) d as Json];
    final shown = cal.length > _history ? cal.sublist(cal.length - _history) : cal;
    final counts = <String, int>{};
    for (final d in shown) {
      counts['${d['status']}'] = (counts['${d['status']}'] ?? 0) + 1;
    }
    final variants = [for (final v in (s['variants'] as List)) v as Json];
    final fc = s['forecast'] as Json;
    final sum = fc['summary'] as Json?;
    final ok = fc['available'] == true && sum != null;
    final vals = ok ? [for (final v in (fc['values'] as List)) v as Json] : <Json>[];
    final period = ok ? ('${(sum['period'] as Map)['from']}', '${(sum['period'] as Map)['to']}') : (shown.isEmpty ? null : ('${shown.first['date']}', '${shown.last['date']}'));
    final lastDate = ok ? sum['last_sale_date'] : (s['period'] as Map?)?['last'];
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      if (ctl.refreshing) ...[const LinearProgressIndicator(minHeight: 3), const SizedBox(height: 8), Text('Memperbarui data...', style: ts(12, FontWeight.w400, Tok.sub)), const SizedBox(height: 8)], // stale numbers must not pass as current
      if (ctl.loadError != null) ...[StateCard(kind: StateKind.failed, title: 'Data penjualan belum dapat dimuat', body: ctl.loadError!, action: ctl.load), const SizedBox(height: 12)],
      Semantics(header: true, child: Text('Prediksi Permintaan 7 Hari', style: ts(18, FontWeight.w700))),
      if (ok) Text('${fmtDate(period!.$1)} – ${fmtDate(period.$2)}', style: ts(14, FontWeight.w600)),
      if (lastDate != null) Text('Data terakhir: ${fmtDate(lastDate)}', style: ts(12, FontWeight.w400, Tok.sub)),
      const SizedBox(height: 12),
      if (variants.isNotEmpty) ...[
        Wrap(spacing: 8, runSpacing: 8, children: [
          _chip('Tanpa varian', ctl.variant == null, () => ctl.setVariant(null)),
          for (final v in variants) _chip('${v['name']}', ctl.variant == v['variant_id'], () => ctl.setVariant('${v['variant_id']}')),
        ]),
        const SizedBox(height: 12),
      ],
      if (cal.isEmpty)
        StateCard(kind: StateKind.empty, title: 'Belum ada data penjualan', body: 'Hari tanpa catatan akan ditandai hilang, bukan nol.', action: _connect, actionLabel: 'Unggah data penjualan')
      else ...[
        if (ok) _summaryCard(sum, unit) else _unavailable(fc),
        const SizedBox(height: 12),
        _chartCard(shown, vals, counts, unit, origin, cal.length),
        if (ok && sum['suggestion'] != null) ...[const SizedBox(height: 12), _suggestion('${sum['suggestion']}')],
        const SizedBox(height: 12),
        _ask(period),
        const SizedBox(height: 4),
        LinkButton(_detail ? 'Sembunyikan detail' : 'Lihat detail', onPressed: () => setState(() => _detail = !_detail), align: Alignment.centerLeft),
        if (_detail) _detailCard(ctl, fc, ok),
      ],
    ]);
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

  Widget _fact(String label, String value, {String? note, double size = 16}) => Padding(
        padding: const EdgeInsets.only(bottom: 10),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(label, style: ts(12, FontWeight.w600, Tok.sub)),
          Text(value, style: ts(size, FontWeight.w700)),
          if (note != null) Text(note, style: ts(12, FontWeight.w400, Tok.sub)),
        ]),
      );

  Widget _summaryCard(Json sum, String unit) {
    final peak = sum['peak'] as Json, base = sum['baseline'] as Json;
    final cu = sum['change_units'] == null ? null : double.tryParse('${sum['change_units']}');
    final span = '${fmtDate(base['from'])} – ${fmtDate(base['to'])}';
    String change = '';
    if (cu != null) {
      final pct = sum['change_pct'];
      final whole = fmtWhole('${sum['change_units']}'.replaceFirst('-', ''));
      change = whole == '0' ? '0 $unit' : '${cu > 0 ? '+' : '-'}$whole $unit';
      if (pct != null) change += ' (${cu > 0 ? '+' : cu < 0 ? '-' : ''}${fmtQty('$pct'.replaceFirst('-', ''))}%)';
    }
    return SoftCard(key: const Key('summary-card'), padding: const EdgeInsets.all(Tok.s16), child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Wrap(spacing: 8, runSpacing: 6, crossAxisAlignment: WrapCrossAlignment.center, children: [
        const Pill('Perkiraan berdasarkan penjualan usaha'),
        if (sum['spike'] != null) const Pill('Potensi lonjakan', dark: true),
      ]),
      const SizedBox(height: 12),
      _fact('Total perkiraan 7 hari', '${fmtWhole(sum['total'])} $unit', size: 24),
      _fact('Hari paling ramai', '${peak['weekday']}, ${fmtDate(peak['date'])} · ${fmtWhole(peak['units'])} $unit'),
      _fact('Perubahan vs 7 hari aktual', cu == null ? 'Belum bisa dibandingkan' : change, note: 'Pembanding: $span'),
      if (sum['baseline_note'] != null) Text('${sum['baseline_note']}', style: ts(12, FontWeight.w500)),
    ]));
  }

  Widget _unavailable(Json fc) => SoftCard(key: const Key('unavailable-card'), padding: const EdgeInsets.all(Tok.s16), child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Semantics(header: true, child: Text('Prediksi belum tersedia', style: ts(15, FontWeight.w700))),
        const SizedBox(height: 4),
        Text('${fc['reason'] ?? 'Data penjualan belum cukup.'}', style: ts(13, FontWeight.w400)),
        const SizedBox(height: 12),
        SecondaryButton('Lengkapi data penjualan', onPressed: _connect),
      ]));

  Widget _chartCard(List<Json> shown, List<Json> vals, Map<String, int> counts, String unit, String origin, int total) => SoftCard(
        key: const Key('trend-card'),
        padding: const EdgeInsets.fromLTRB(12, 14, 12, 8),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Semantics(header: true, child: Text(vals.isEmpty ? 'Penjualan aktual' : 'Penjualan aktual dan prediksi', style: ts(15, FontWeight.w700))),
          const SizedBox(height: 8),
          Segments(labels: const ['14 hari', '30 hari'], index: _history == 14 ? 0 : 1, onChanged: (i) => setState(() => _history = i == 0 ? 14 : 30)),
          const SizedBox(height: 8),
          TrendChart(days: shown, unit: unit, forecast: vals),
          const SizedBox(height: 8),
          _legend(counts, vals.isNotEmpty, unit, origin),
          LinkButton(_table ? 'Sembunyikan tabel' : 'Lihat sebagai tabel', onPressed: () => setState(() => _table = !_table), align: Alignment.centerLeft),
          if (_table) _tableView(shown, vals, unit),
        ]),
      );

  Widget _legend(Map<String, int> counts, bool hasForecast, String unit, String origin) => Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Wrap(spacing: 14, runSpacing: 6, children: [
          Row(mainAxisSize: MainAxisSize.min, children: [const SeriesMark(forecast: false), const SizedBox(width: 6), Text('Aktual', style: ts(12, FontWeight.w500, Tok.sub)), const SizedBox(width: 6), OriginLabel(origin)]),
          if (hasForecast) Row(mainAxisSize: MainAxisSize.min, children: [const SeriesMark(forecast: true), const SizedBox(width: 6), Text('Prediksi · Perkiraan', style: ts(12, FontWeight.w500, Tok.sub))]),
          for (final k in dayLabels.keys.where((k) => k != 'terjual' && (counts[k] ?? 0) > 0)) _key(DayMark(k), '${dayLabels[k]}: ${counts[k]} hari'),
        ]),
        const SizedBox(height: 4),
        Text('$unit per hari', style: ts(12, FontWeight.w400, Tok.sub)),
      ]);

  Widget _key(Widget mark, String text) => Row(mainAxisSize: MainAxisSize.min, children: [
        mark,
        const SizedBox(width: 6),
        Flexible(child: Text(text, style: ts(12, FontWeight.w500, Tok.sub))),
      ]);

  Widget _tableView(List<Json> days, List<Json> vals, String unit) {
    Widget row(String date, String kind, String value) => Container(
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
          decoration: const BoxDecoration(border: Border(bottom: BorderSide(color: Tok.divider))),
          child: Row(children: [
            SizedBox(width: 92, child: Text(fmtDate(date), style: ts(12, FontWeight.w500))),
            Expanded(child: Text(kind, style: ts(12, FontWeight.w400))),
            Text(value, style: ts(12, FontWeight.w600)),
          ]),
        );
    return Container(
      margin: const EdgeInsets.only(top: 4),
      decoration: BoxDecoration(border: Border.all(color: Tok.divider), borderRadius: BorderRadius.circular(Tok.rInput)),
      child: Column(children: [
        for (final v in vals.reversed) row('${v['date']}', 'Prediksi', fmtWhole(v['units'])),
        for (final d in days.reversed)
          row('${d['date']}', dayLabels['${d['status']}'] ?? '${d['status']}', d['status'] == 'nol terkonfirmasi' ? '0 (terkonfirmasi)' : d['units'] == null ? '-' : fmtQty(d['units'])),
      ]),
    );
  }

  Widget _suggestion(String text) => SoftCard(key: const Key('suggestion-card'), tint: true, padding: const EdgeInsets.all(Tok.s16), child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Semantics(header: true, child: Text('Saran', style: ts(14, FontWeight.w700))),
        const SizedBox(height: 4),
        Text(text, style: ts(14, FontWeight.w400)),
      ]));

  Widget _ask((String, String)? period) => SoftCard(padding: const EdgeInsets.all(Tok.s16), child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Semantics(header: true, child: Text('Tanya Data Usaha', style: ts(15, FontWeight.w700))),
        const SizedBox(height: 4),
        const SizedBox(height: 8),
        PrimaryButton('Konsultasikan', onPressed: () => Navigator.of(context).push(MaterialPageRoute<void>(builder: (_) => DataChatScreen(product: widget.product, period: period)))),
      ]));

  Widget _detailCard(OpsCtl ctl, Json fc, bool ok) {
    final stored = ctl.forecasts.isEmpty ? null : ctl.forecasts.first;
    final isPro = AppScope.of(context).business?.isPro ?? false;
    return SoftCard(key: const Key('detail-card'), padding: const EdgeInsets.all(Tok.s16), child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      if (ok) ...[
        Text('Metode: ${fc['method']}', style: ts(13, FontWeight.w500)),
        Text('${fc['eligible_days']} hari lengkap berurutan sampai ${fmtDate(fc['cutoff'])}. Prakiraan model, bukan angka pasti.', style: ts(12, FontWeight.w400, Tok.sub)),
      ],
      Text('Hari tanpa catatan tidak dihitung nol.', style: ts(12, FontWeight.w400, Tok.sub)),
      if (fc['note'] != null) Text('${fc['note']}', style: ts(12, FontWeight.w400, Tok.sub)),
      if (ok) ...[
        const SizedBox(height: 8),
        if (stored != null && stored['current'] == true)
          Text('Prakiraan ini sudah tersimpan (${fmtDate(stored['created_at'])}).', style: ts(12, FontWeight.w500))
        else if (!isPro)
          const ProLock(feature: 'Simpan prakiraan', stays: 'Grafik penjualan dan prediksi yang tampil tetap bisa dibaca.')
        else
          SecondaryButton('Simpan prakiraan', onPressed: ctl.busy ? null : ctl.storeForecast),
      ],
      if (stored != null) ..._eval(stored),
      if (ctl.actionError != null) ...[const SizedBox(height: 8), Notice(ctl.actionError!)],
      if (_post != null) ...[const SizedBox(height: 8), PosCard(ctl: _post!, compact: true)],
    ]));
  }

  List<Widget> _eval(Json f) {
    final e = f['evaluation'] as Json?;
    if (e == null) return const [];
    return [
      const SizedBox(height: 8),
      if (e['available'] == true)
        Text(
            'Evaluasi prakiraan tersimpan: MAE ${fmtQty(e['mae'])}${e['mape'] != null ? ', MAPE ${'${e['mape']}'.replaceAll('.', ',')}%' : ''}; pembanding nilai terakhir MAE ${fmtQty(e['baseline_mae'])}. '
            '${e['better_than_baseline'] == true ? 'Lebih baik dari pembanding.' : 'Belum lebih baik dari pembanding.'}',
            style: ts(12, FontWeight.w500))
      else
        Text('Evaluasi belum tersedia: ${e['reason'] ?? 'belum ada hari aktual lengkap'}', style: ts(12, FontWeight.w400, Tok.sub)),
    ];
  }
}
