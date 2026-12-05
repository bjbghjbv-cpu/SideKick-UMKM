import 'package:flutter_test/flutter_test.dart';
import 'package:sidekick_app/ui/labels.dart';

void main() {
  test('import preview reading uses Indonesian labels, never snake_case backend keys', () {
    final s = interpretedLine({
      'tanggal': '2026-12-01', 'jumlah': '5', 'harga_satuan': '29000', 'satuan': 'per botol', 'varian': 'varian tercatat',
      'pemakaian_puncak': '10', 'kapasitas': '20', 'peran': 'pembeli', 'sumber': 'marketplace', 'versi': 2, 'kosong': null, 'salah': false,
    });
    expect(s, 'Tanggal 2026-12-01 · Jumlah 5 · Harga satuan 29000 · Satuan per botol · Varian varian tercatat · '
        'Pemakaian puncak 10 · Kapasitas 20 · Peran pembeli · Sumber marketplace · Versi 2');
    expect(RegExp(r'[a-z]+_[a-z]+').hasMatch(s), isFalse);
  });

  test('an unknown key is shown humanised, not as raw snake_case', () {
    expect(interpretedLine({'batas_atas': '3'}), 'Batas atas 3');
  });
}
