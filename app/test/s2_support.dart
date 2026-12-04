/// Server answer of POST .../imports/analyze for tests (S2). [uses] overrides per use.
Map<String, dynamic> analysisJson({
  String recommended = 'transaksi',
  List<Map<String, dynamic>>? columns,
  Map<String, Map<String, dynamic>>? uses,
  Map<String, dynamic>? ai,
}) {
  Map<String, dynamic> use(String label, bool ok, Map<String, String> mapping, {List<Map<String, dynamic>> ambiguous = const [], String reason = 'Kolom wajib terbaca.', List<List<String>> roles = const []}) => {
        'label': label, 'ok': ok, 'reason': reason, 'mapping': mapping, 'sources': {for (final k in mapping.keys) k: 'sinonim'}, 'ambiguous': ambiguous,
        'roles': [for (final r in roles) {'id': r[0], 'label': r[1]}],
      };
  const tx = [['tanggal', 'Tanggal'], ['jumlah', 'Jumlah terjual (unit)'], ['harga_satuan', 'Harga satuan']];
  final base = <String, Map<String, dynamic>>{
    'transaksi': use('Penjualan (tanggal dan unit terjual)', true, {'tanggal': 'tanggal', 'jumlah': 'jumlah'}, roles: tx),
    'stok': use('Stok per tanggal', true, {'tanggal': 'tanggal', 'jumlah': 'jumlah'}, roles: tx),
    'ulasan': use('Ulasan pelanggan', false, {'tanggal': 'tanggal'}, reason: 'Kolom isi ulasan belum ditemukan.', roles: [['tanggal', 'Tanggal'], ['ulasan', 'Isi ulasan']]),
    'dataset': use('Dataset usaha: analisis harga, biaya, laba, margin', false, {}, reason: 'Kolom harga jual belum ditemukan.', roles: [['harga', 'Harga jual'], ['biaya', 'Biaya per unit']]),
  };
  return {
    'file_name': 'penjualan.csv', 'delimiter': 'koma', 'total_rows': 3,
    'columns': columns ?? [
      {'key': 'tanggal', 'name': 'tanggal', 'type': 'tanggal', 'filled': 3, 'distinct': 3, 'samples': ['2026-12-01']},
      {'key': 'jumlah', 'name': 'jumlah', 'type': 'angka', 'filled': 3, 'distinct': 3, 'samples': ['3']},
    ],
    'sample_rows': [], 'uses': {...base, ...?uses}, 'recommended': recommended, 'ai': ai ?? {'status': 'tidak_dipakai', 'message': null},
    'product': {'product_id': 'p1', 'name': 'Keripik', 'price': 10000.0, 'unit': 'per bungkus', 'version_no': 1, 'business': 'Toko Uji', 'products_in_business': 1},
  };
}
