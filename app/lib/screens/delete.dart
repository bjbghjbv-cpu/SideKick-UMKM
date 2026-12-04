import 'package:material_ui/material_ui.dart';

import '../core/api.dart';
import '../core/app_state.dart';
import '../core/models.dart';
import '../core/theme.dart';

const _versionLabels = {
  'analysis_runs': 'analisis',
  'recommendation_runs': 'rekomendasi',
  'real_tests': 'uji nyata',
  'hypotheses': 'hipotesis',
  'messages': 'pesan wawancara',
};
const _productLabels = {
  'versions': 'versi',
  'personas': 'persona',
  'analysis_runs': 'analisis',
  'recommendation_runs': 'rekomendasi',
  'real_tests': 'uji nyata',
  'customer_reviews': 'ulasan pelanggan',
  'transactions': 'transaksi',
  'stock_snapshots': 'catatan stok',
  'data_imports': 'impor data',
  'whatif_scenarios': 'skenario What-If',
  'ops_plans': 'rencana operasional',
};

String _impactText(Map impact, Map<String, String> labels) {
  final parts = [
    for (final e in labels.entries)
      if (((impact[e.key] as num?) ?? 0) > 0) '${impact[e.key]} ${e.value}',
  ];
  return parts.isEmpty
      ? 'Tidak ada data terkait yang ikut tersembunyi.'
      : 'Ikut tersembunyi: ${parts.join(', ')}.';
}

final _inFlight = <String>{}; // a second tap while a flow runs never opens a second dialog or a second DELETE

/// Confirm dialog. "Batal" has the initial focus; Escape, tapping outside and Android back all cancel.
Future<bool> _confirm(
  BuildContext context, {
  required String title,
  required List<String> body,
  required String action,
  String? extraAction,
}) async {
  final r = await showDialog<String>(
    context: context,
    builder: (_) => _ConfirmDelete(
      title: title,
      body: body,
      action: action,
      extraAction: extraAction,
    ),
  );
  return r == 'delete';
}

class _ConfirmDelete extends StatefulWidget {
  const _ConfirmDelete({
    required this.title,
    required this.body,
    required this.action,
    this.extraAction,
  });
  final String title, action;
  final String? extraAction;
  final List<String> body;
  @override
  State<_ConfirmDelete> createState() => _ConfirmDeleteState();
}

class _ConfirmDeleteState extends State<_ConfirmDelete> {
  bool _chosen = false; // a double tap on the destructive button pops once only
  void _pick(String v) {
    if (_chosen) return;
    _chosen = true;
    Navigator.of(context).pop(v);
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
    backgroundColor: Tok.white,
    title: Semantics(
      header: true,
      child: Text(widget.title, style: ts(17, FontWeight.w700)),
    ),
    content: SingleChildScrollView(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          for (final t in widget.body)
            Padding(
              padding: const EdgeInsets.only(bottom: 8),
              child: Text(t, style: ts(14, FontWeight.w400)),
            ),
        ],
      ),
    ),
    actions: [
      // stacked full-width actions (Figma dialog): a long label never breaks inside a word, the safe button comes first
      Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        TextButton(
            autofocus: true,
            style: buttonStyle(filled: false),
            onPressed: () => _pick('cancel'),
            child: const Text('Batal'),
          ),
        const SizedBox(height: 8),
        FilledButton(
            style: dangerButtonStyle(),
            onPressed: () => _pick('delete'),
            child: Text(widget.action, textAlign: TextAlign.center),
          ),
      ]),
    ],
  );
}

/// Hapus versi: name + Vn + the server's impact. The last version cannot go: the dialog says so and offers "Hapus produk"
/// with its own confirmation. Returns true when this version no longer exists (also when it was already gone).
Future<bool> deleteVersionFlow(BuildContext context, Product p, int no) async {
  final key = 'v:${p.id}:$no';
  if (!_inFlight.add(key)) return false;
  final app = AppScope.read(context);
  final messenger = ScaffoldMessenger.of(context);
  final name = p.latest.name;
  try {
    final b = app.business!.id;
    final path = '/businesses/$b/products/${p.id}/versions/$no';
    final Map impact;
    try {
      impact = await app.api.get('$path/delete-impact') as Map;
    } on NetworkFailure {
      messenger.showSnackBar(
        const SnackBar(
          content: Text(
            'Tidak dapat terhubung ke server. Tidak ada yang dihapus.',
          ),
        ),
      );
      return false;
    } on ApiException catch (e) {
      messenger.showSnackBar(SnackBar(content: Text(e.message)));
      return false;
    }
    if (!context.mounted) return false;
    if (impact['is_last'] == true) return await _lastVersion(context, p);
    final ok = await _confirm(
      context,
      title: 'Hapus versi V$no?',
      body: [
        '$name, versi $no akan dihapus. Versi lain dan nomornya tetap.',
        _impactText(impact, _versionLabels),
        '${impact['note'] ?? 'Data disimpan di server tetapi tidak ditampilkan lagi.'}',
      ],
      action: 'Hapus versi V$no',
    );
    if (!ok) return false;
    try {
      await app.api.send('DELETE', path);
    } on NetworkFailure {
      messenger.showSnackBar(
        const SnackBar(
          content: Text(
            'Tidak dapat terhubung ke server. Versi belum dihapus.',
          ),
        ),
      );
      return false;
    } on ApiException catch (e) {
      if (e.code == 'last_version') {
        return context.mounted ? await _lastVersion(context, p) : false;
      }
      if (e.status != 404) {
        messenger.showSnackBar(SnackBar(content: Text(e.message)));
        return false;
      }
    }
    app.versionChoice.remove(
      p.id,
    ); // the remaining valid (latest) version is shown next
    try {
      await app.refreshProducts(silent: true);
    } catch (_) {}
    app.invalidateProduct(p.id);
    messenger.showSnackBar(
      SnackBar(content: Text('Versi V$no dihapus. Versi lain tidak berubah.')),
    );
    return true;
  } finally {
    _inFlight.remove(key);
  }
}

Future<bool> _lastVersion(BuildContext context, Product p) async {
  final go = await _confirm(
    context,
    title: 'Ini versi terakhir',
    body: [
      'Versi terakhir tidak bisa dihapus sendiri karena produk harus punya satu versi.',
      'Kalau memang tidak dipakai lagi, hapus seluruh produk "${p.latest.name}". Kamu akan diminta konfirmasi tersendiri.',
    ],
    action: 'Hapus produk',
  );
  if (!go || !context.mounted) return false;
  return await deleteProductFlow(context, p);
}

/// Hapus produk: name + the server's impact and the soft-delete note. Returns true when the product is gone.
Future<bool> deleteProductFlow(BuildContext context, Product p) async {
  final key = 'p:${p.id}';
  if (!_inFlight.add(key)) return false;
  final app = AppScope.read(context);
  final messenger = ScaffoldMessenger.of(context);
  try {
    final path = '/businesses/${app.business!.id}/products/${p.id}';
    final Map impact;
    try {
      impact = await app.api.get('$path/delete-impact') as Map;
    } on NetworkFailure {
      messenger.showSnackBar(
        const SnackBar(
          content: Text(
            'Tidak dapat terhubung ke server. Tidak ada yang dihapus.',
          ),
        ),
      );
      return false;
    } on ApiException catch (e) {
      messenger.showSnackBar(SnackBar(content: Text(e.message)));
      return false;
    }
    if (!context.mounted) return false;
    final ok = await _confirm(
      context,
      title: 'Hapus produk ${p.latest.name}?',
      body: [
        'Seluruh produk akan hilang dari daftar, termasuk semua versinya.',
        _impactText(impact, _productLabels),
        '${impact['note'] ?? 'Data disimpan di server tetapi tidak ditampilkan lagi.'}',
      ],
      action: 'Hapus produk',
    );
    if (!ok) return false;
    try {
      await app.api.send('DELETE', path);
    } on NetworkFailure {
      messenger.showSnackBar(
        const SnackBar(
          content: Text(
            'Tidak dapat terhubung ke server. Produk belum dihapus.',
          ),
        ),
      );
      return false;
    } on ApiException catch (e) {
      if (e.status != 404) {
        messenger.showSnackBar(SnackBar(content: Text(e.message)));
        return false;
      }
    }
    app.versionChoice.remove(p.id);
    if (app.activeProductId == p.id) app.activeProductId = null;
    app.invalidateProduct(p.id);
    try {
      await app.refreshProducts(silent: true);
    } catch (_) {}
    messenger.showSnackBar(
      SnackBar(content: Text('Produk ${p.latest.name} dihapus.')),
    );
    return true;
  } finally {
    _inFlight.remove(key);
  }
}
