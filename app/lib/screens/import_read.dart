import 'package:material_ui/material_ui.dart';

import '../core/analysis.dart' show Json;
import '../core/models.dart' show rupiah;
import '../core/ops.dart' show fmtQty;
import '../core/theme.dart';
import '../ui/labels.dart';
import '../ui/widgets.dart';

/// Required roles per use, same rule as the backend (`mapping._REQUIRED`); the server still validates.
bool mappingReady(String kind, Map<String, String> m) {
  final r = m.values.toSet();
  return switch (kind) {
    'ulasan' => r.contains('tanggal') && (r.contains('ulasan') || r.contains('alasan_batal')),
    'dataset' => r.contains('harga'),
    _ => r.contains('tanggal') && r.contains('jumlah'),
  };
}

/// Role used by two columns, or null.
String? duplicatedRole(Map<String, String> m) {
  final seen = <String>{};
  for (final r in m.values) {
    if (r.isNotEmpty && !seen.add(r)) return r;
  }
  return null;
}

const _short = {'transaksi': 'Penjualan', 'stok': 'Stok', 'ulasan': 'Ulasan', 'dataset': 'Dataset usaha'};

/// Required roles not yet chosen (for the "Pilih arti kolom" hint).
List<String> _needed(String kind, Map<String, String> m) {
  final r = m.values.toSet();
  return switch (kind) {
    'ulasan' => [if (!r.contains('tanggal')) 'tanggal', if (!r.contains('ulasan') && !r.contains('alasan_batal')) 'ulasan'],
    'dataset' => ['harga'],
    _ => [if (!r.contains('tanggal')) 'tanggal', if (!r.contains('jumlah')) 'jumlah'],
  };
}

List<Json> _list(Object? v) => [for (final x in (v as List? ?? const [])) x as Json];

/// What SIDEKICK read from the file, the use it suggests and one dropdown per column to correct its meaning.
class FileReadView extends StatelessWidget {
  const FileReadView({super.key, required this.analysis, required this.kind, required this.mapping, required this.onKind, required this.onMap});
  final Json analysis;
  final String kind;
  final Map<String, String> mapping;
  final ValueChanged<String> onKind;
  final void Function(String column, String role) onMap;

  @override
  Widget build(BuildContext context) {
    final uses = analysis['uses'] as Json;
    final use = uses[kind] as Json;
    final roles = _list(use['roles']);
    final label = {for (final r in roles) '${r['id']}': '${r['label']}'};
    final cols = _list(analysis['columns']);
    final byKey = {for (final c in cols) '${c['key']}': c};
    final ai = analysis['ai'] as Json?;
    final prod = analysis['product'] as Json?;
    final dup = duplicatedRole(mapping);
    final ambiguous = [
      for (final a in _list(use['ambiguous'])) if (!mapping.values.contains(a['role'])) a
    ];
    final sources = (use['sources'] as Map? ?? const {});
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      const SizedBox(height: Tok.s12),
      Semantics(
          header: true,
          child: Text('Berkas dibaca: ${analysis['total_rows']} baris, ${cols.length} kolom, pemisah ${analysis['delimiter']}', style: ts(15, FontWeight.w700))),
      if (prod != null)
        Padding(
          padding: const EdgeInsets.only(top: 4),
          child: Text(
              kind == 'dataset'
                  ? 'Dataset disimpan untuk usaha ${prod['business']}, terpisah dari transaksi. Harga produk aktif: ${prod['name']}.'
                  : 'Akan disimpan untuk produk ${prod['name']} (usaha ${prod['business']}).'
                      '${(prod['products_in_business'] as num? ?? 1) > 1 ? ' Usaha ini punya ${prod['products_in_business']} produk; pastikan berkas ini untuk produk tersebut.' : ''}',
              style: ts(13, FontWeight.w400, Tok.sub)),
        ),
      if (ai != null && ai['status'] != 'tidak_dipakai' && ai['message'] != null) ...[const SizedBox(height: 8), Notice('${ai['message']}', error: false)],
      const SizedBox(height: Tok.s12),
      Text('Untuk apa berkas ini dipakai?', style: ts(13, FontWeight.w700)),
      const SizedBox(height: 4),
      Wrap(spacing: 8, runSpacing: 8, children: [
        for (final e in uses.entries)
          ChoiceChip(
            key: Key('use-${e.key}'),
            label: Text('${_short[e.key] ?? e.key}${analysis['recommended'] == e.key ? ' (disarankan)' : ''}'),
            selected: kind == e.key,
            onSelected: (_) => onKind(e.key),
          ),
      ]),
      const SizedBox(height: 4),
      Text('${use['label']}', style: ts(13, FontWeight.w600)),
      Text(kind == 'dataset' ? 'Kartu ini hanya saran. Dataset usaha dianalisis harga, biaya, laba, dan margin; tidak dibuat menjadi transaksi.' : 'Kartu ini hanya saran; Anda yang memilih.', style: ts(12, FontWeight.w400, Tok.sub)),
      if (!mappingReady(kind, mapping)) ...[
        const SizedBox(height: 8),
        Notice(
            'Pilih arti kolom untuk: ${[for (final r in _needed(kind, mapping)) label[r] ?? r].join(', ')}.${ambiguous.isEmpty ? '' : ' Beberapa kolom mirip; lihat contoh nilainya di bawah.'}',
            error: false),
      ],
      const SizedBox(height: Tok.s12),
      Text('Arti tiap kolom', style: ts(13, FontWeight.w700)),
      for (final k in byKey.keys)
        Container(
          margin: const EdgeInsets.only(top: 6),
          padding: const EdgeInsets.all(8),
          decoration: BoxDecoration(border: Border.all(color: Tok.divider), borderRadius: BorderRadius.circular(Tok.rInput)),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text('${byKey[k]!['name']} · ${byKey[k]!['type']}', style: ts(13, FontWeight.w600)),
            Text('contoh: ${(byKey[k]!['samples'] as List).join(', ')}', style: ts(12, FontWeight.w400, Tok.sub)),
            Row(children: [
              Expanded(
                child: Semantics(
                  label: 'Arti kolom ${byKey[k]!['name']}',
                  child: DropdownButton<String>(
                    key: Key('map-$k'),
                    isExpanded: true,
                    value: mapping[k] ?? '',
                    items: [
                      const DropdownMenuItem(value: '', child: Text('Tidak dipakai')),
                      for (final r in label.entries) DropdownMenuItem(value: r.key, child: Text(r.value)),
                    ],
                    onChanged: (v) => onMap(k, v ?? ''),
                  ),
                ),
              ),
              if (sources[k] == 'ai') Padding(padding: const EdgeInsets.only(left: 8), child: const Pill('dibaca AI')),
            ]),
          ]),
        ),
      for (final a in ambiguous) ...[
        const SizedBox(height: 8),
        Notice(
            'Kolom mana yang berisi ${label['${a['role']}']?.toLowerCase() ?? a['role']}? Pilih di daftar kolom: '
            '${[for (final c in (a['columns'] as List)) '"${byKey['$c']?['name'] ?? c}" (contoh ${((byKey['$c']?['samples'] as List?) ?? const []).join(', ')})'].join(' atau ')}',
            error: false),
      ],
      if (dup != null) ...[const SizedBox(height: 8), Notice('Dua kolom memakai peran yang sama (${label[dup] ?? dup}). Pilih satu kolom saja.')],
    ]);
  }
}

String _n(Object? v, {bool rp = false}) {
  if (v == null) return '-';
  final d = (v as num).toDouble();
  final s = fmtQty(d == d.roundToDouble() ? d.round() : double.parse(d.toStringAsFixed(2)));
  return rp ? 'Rp$s' : s;
}

String _pct(Object? v) => v == null ? '-' : '${((v as num) * 100).toStringAsFixed(0)}%';

/// Deterministic analysis of a business dataset (never sales): distributions, segments, margin extremes, price position.
class DatasetAnalysisView extends StatelessWidget {
  const DatasetAnalysisView(this.j, {super.key});
  final Json j;

  @override
  Widget build(BuildContext context) {
    final an = j['analysis'] as Json;
    final dist = an['distribution'] as Json;
    final pos = an['price_position'] as Json?;
    final bad = _list(j['rejected_rows']);
    Widget h(String t) => Padding(padding: const EdgeInsets.only(top: Tok.s12, bottom: 4), child: Semantics(header: true, child: Text(t, style: ts(13, FontWeight.w700))));
    String distLine(String k, String name, {bool rp = true, bool pct = false}) {
      final d = dist[k] as Json?;
      if (d == null) return '';
      String f(Object? v) => pct ? _pct(v) : _n(v, rp: rp);
      return '$name: median ${f(d['median'])}, rentang ${f(d['min'])} sampai ${f(d['max'])}, rata-rata ${f(d['mean'])}';
    }

    Widget card(Json r) => Text(
        'Baris ${r['row']}${r['bisnis'] != null ? ' · ${r['bisnis']}' : ''}${r['target'] != null ? ' (${r['target']})' : ''}: harga ${_n(r['harga'], rp: true)}, biaya ${_n(r['biaya'], rp: true)}, margin ${_pct(r['margin'])}',
        style: ts(13, FontWeight.w400));
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      const SizedBox(height: Tok.s16),
      Semantics(header: true, liveRegion: true, child: Text('Dataset usaha: ${j['valid']} baris valid', style: ts(15, FontWeight.w700))),
      Text('${j['transactions_created']} transaksi dibuat. Berkas ini bukan riwayat penjualan.', style: ts(13, FontWeight.w400, Tok.sub)),
      const SizedBox(height: 6),
      Wrap(spacing: 6, children: [if (j['origin'] != null) OriginLabel('${j['origin']}')]),
      if (j['already_saved'] == true && j['written'] != true) ...[const SizedBox(height: 8), const Notice('Berkas ini sudah tersimpan sebagai dataset. Menyimpan lagi tidak menambah apa pun.', error: false)],
      for (final n in (an['notes'] as List)) ...[const SizedBox(height: 8), Notice('$n', error: false)],
      h('Sebaran'),
      for (final l in [distLine('harga', 'Harga jual'), distLine('biaya', 'Biaya per unit'), distLine('profit', 'Laba per unit'), distLine('margin', 'Margin', pct: true)])
        if (l.isNotEmpty) Padding(padding: const EdgeInsets.only(bottom: 2), child: Text(l, style: ts(13, FontWeight.w400))),
      if ((an['segments'] as List).isNotEmpty) ...[
        h('Menurut segmen target'),
        for (final s in _list(an['segments']))
          Text(
              '${s['target']}: ${s['count']} baris, median harga ${_n(s['harga_median'], rp: true)}, median laba ${_n(s['profit_median'], rp: true)}, margin median ${_pct(s['margin_median'])}'
              '${s['estimasi_demand_rata2'] != null ? ', estimasi permintaan rata-rata ${_n(s['estimasi_demand_rata2'])} (perkiraan)' : ''}',
              style: ts(13, FontWeight.w400)),
      ],
      if ((an['top_margin'] as List).isNotEmpty) ...[
        h('Margin tertinggi'),
        for (final r in _list(an['top_margin'])) card(r),
        h('Margin terendah'),
        for (final r in _list(an['bottom_margin'])) card(r),
      ],
      h('Harga produk aktif dibanding dataset'),
      if (pos != null && pos['comparable'] == true)
        Text('Harga ${rupiah('${pos['product_price']}')} berada di persentil ${pos['percentile']} dari ${pos['n']} baris "${pos['matched_name']}" (median ${_n(pos['median'], rp: true)}). ${pos['note']}', style: ts(13, FontWeight.w400))
      else
        Text('${pos?['reason'] ?? 'Tidak ditampilkan.'}', style: ts(13, FontWeight.w400, Tok.sub)),
      if (bad.isNotEmpty) ...[
        h('Baris yang perlu diperbaiki (${j['rejected']})'),
        for (final r in bad) Text('Baris ${r['row']}: ${r['reason']}', style: ts(13, FontWeight.w500, Tok.error)),
      ],
    ]);
  }
}

/// Opens a saved dataset's analysis (fetched from the server, so it is the stored file, not a cached preview).
class DatasetSheet extends StatelessWidget {
  const DatasetSheet({super.key, required this.detail, required this.onClose});
  final Future<Json> detail;
  final VoidCallback onClose;
  @override
  Widget build(BuildContext context) => FutureBuilder<Json>(
        future: detail,
        builder: (c, s) => ListView(padding: const EdgeInsets.fromLTRB(Tok.s20, 0, Tok.s20, Tok.s20), shrinkWrap: true, children: [
          Row(children: [
            Expanded(child: Semantics(header: true, child: Text('Analisis dataset ${s.data?['file_name'] ?? ''}', style: ts(17, FontWeight.w700)))),
            IconButton(tooltip: 'Tutup', icon: const Icon(Icons.close), onPressed: onClose, style: const ButtonStyle(minimumSize: WidgetStatePropertyAll(Size(48, 48)))),
          ]),
          if (s.hasError) const StateCard(kind: StateKind.failed, title: 'Analisis dataset belum dapat dimuat', body: 'Analisis dataset tidak dapat dimuat. Tutup lalu coba lagi.') else if (!s.hasData) const StateCard(kind: StateKind.loading, title: 'Membuka analisis dataset...') else DatasetAnalysisView(s.data!),
        ]),
      );
}
