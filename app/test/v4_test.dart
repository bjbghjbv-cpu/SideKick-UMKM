import 'dart:convert';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';
import 'package:sidekick_app/core/api.dart';
import 'package:sidekick_app/core/app_state.dart';
import 'package:sidekick_app/core/models.dart';
import 'package:sidekick_app/core/nav.dart';
import 'package:sidekick_app/core/storage.dart';
import 'package:sidekick_app/core/theme.dart';
import 'package:sidekick_app/screens/chat.dart';
import 'package:sidekick_app/screens/connect.dart';
import 'package:sidekick_app/screens/data_chat.dart';
import 'package:sidekick_app/ui/labels.dart';

http.Response _json(Object o, [int s = 200]) => http.Response(jsonEncode(o), s, headers: {'content-type': 'application/json; charset=utf-8'});

const _dc = '/businesses/b1/products/p1/data-chat';

Map<String, dynamic> _reply(String id, String content, {String status = 'tidak_perlu', String? expl, List<Map<String, dynamic>> quotes = const [], List<Map<String, dynamic>>? refs, bool empty = false, String? reset}) => {
      'message_id': id, 'seq': 2, 'role': 'assistant', 'kind': 'jawaban', 'content': content, 'origin': 'Data Aktual', 'label': 'Data Aktual',
      'intent': 'total', 'facts': {}, 'quotes': quotes, 'empty': empty, 'action': empty ? 'unggah_penjualan' : null,
      'refs': refs ?? [{'n': 1, 'id': 'r1', 'kind': 'penjualan', 'label': 'Penjualan harian · 1–7 Des', 'origin': 'Data Aktual', 'period': {'from': '2026-12-01', 'to': '2026-12-07'}, 'rows_count': 7}],
      'ai_status': status, 'ai_message': status == 'gagal' ? 'Penjelasan AI belum tersedia' : null, 'reset_at': reset, 'explanation': expl,
    };

class Api {
  Api({List<Map<String, dynamic>>? history, this.onAsk, this.explainStatus = 200}) : history = history ?? [];
  final List<Map<String, dynamic>> history;
  final Map<String, dynamic> Function(String text)? onAsk;
  int explainStatus;
  String refKind = 'penjualan';
  final asks = <http.Request>[], explains = <http.Request>[], gets = <String>[];
  late final client = MockClient((req) async {
    final p = req.url.path;
    if (req.method == 'GET') {
      gets.add(p);
      if (p == _dc) return _json({'messages': history, 'quota': {}});
      if (p.startsWith('$_dc/messages/') && p.contains('/refs/')) {
        return _json({
          'n': 1, 'id': 'r1', 'kind': refKind, 'label': 'Penjualan harian · 1–7 Des', 'origin': 'Data Aktual', 'period': {'from': '2026-12-01', 'to': '2026-12-07'},
          'rows': [for (var i = 1; i <= 7; i++) {'date': '2026-12-0$i', 'status': 'terjual', 'units': '${10 + i}'}],
          'note': 'Salinan data saat pertanyaan dijawab.',
        });
      }
      return _json({'message': 'x'}, 404);
    }
    if (p == '$_dc/messages') {
      asks.add(req);
      final text = (jsonDecode(req.body) as Map)['message'] as String;
      return _json({'replayed': false, 'user_message': {'message_id': 'q${asks.length}', 'role': 'user', 'kind': 'pertanyaan', 'content': text}, 'reply': onAsk!(text)}, 201);
    }
    if (p.endsWith('/explain')) {
      explains.add(req);
      if (explainStatus == 429) return _json({'message': 'Batas', 'code': 'chat_quota', 'reset_at': '2026-12-06T00:00:00+07:00'}, 429);
      return _json({'reply': _reply('a1', 'Total penjualan 7 hari: 84 bungkus.', status: 'ok', expl: 'Penjualan naik di akhir pekan.')});
    }
    return _json({'message': 'x'}, 404);
  });
}

AppState _app(Api m) {
  final a = AppState(api: ApiClient(client: m.client, baseUrl: 'http://t'), store: MemoryStore())..api.token = 't';
  a.business = Business('b1', 'Toko Uji', 1, 1, plan: 'pro');
  a.businesses = [a.business!];
  a.products = [Product('p1', 1, ProductVersion(productId: 'p1', versionNo: 1, stage: 'Sudah dijual', name: 'Keripik', description: 'd', industry: 'F&B', price: '10000.00', unit: 'per bungkus', target: 't', variants: []))];
  return a;
}

Future<void> _settle(WidgetTester t) async {
  for (var i = 0; i < 6; i++) {
    await t.pump(const Duration(milliseconds: 80));
  }
}

Future<void> _open(WidgetTester t, Api m, {(String, String)? period, double w = 390}) async {
  t.view.physicalSize = Size(w, 900);
  t.view.devicePixelRatio = 1;
  addTearDown(t.view.reset);
  final a = _app(m);
  await t.pumpWidget(AppScope(state: a, child: MaterialApp(navigatorKey: rootNavigatorKey, theme: buildTheme(), home: DataChatScreen(product: a.products.first, period: period))));
  await _settle(t);
}

Future<void> _ask(WidgetTester t, String q) async {
  await t.enterText(find.byKey(const Key('dc-input')), q);
  await t.pump(); // the send button enables after the draft changes
  await t.tap(find.byKey(const Key('dc-send')));
  await _settle(t);
}

void main() {
  const total = 'Total penjualan 1–7 Des: 84 bungkus.';

  testWidgets('kirim pertanyaan: kalimat angka, penjelasan, label asal, chip sumber; chip membuka panel berisi baris harian', (t) async {
    final m = Api(onAsk: (_) => _reply('a1', total, status: 'ok', expl: 'Akhir pekan paling ramai.'));
    await _open(t, m);
    expect(find.text('Berapa total penjualan minggu lalu?'), findsOneWidget); // contoh pertanyaan saat kosong
    await _ask(t, 'Berapa total penjualan 1-7 Des?');
    expect(find.text(total), findsOneWidget);
    expect(find.text('Akhir pekan paling ramai.'), findsOneWidget);
    expect(find.byType(OriginLabel), findsOneWidget);
    expect(find.text('Berapa total penjualan minggu lalu?'), findsNothing);
    expect(m.asks.single.headers['Idempotency-Key'], isNotEmpty);
    await t.tap(find.text('Penjualan harian · 1–7 Des'));
    await _settle(t);
    expect(find.text('Sumber: Penjualan harian · 1–7 Des'), findsOneWidget);
    expect(find.text('3 Des 2026'), findsOneWidget);
    expect(find.text('13'), findsOneWidget);
    await t.sendKeyEvent(LogicalKeyboardKey.escape); // sheet closes with Escape/back, focus returns
    await _settle(t);
    expect(find.text('Sumber: Penjualan harian · 1–7 Des'), findsNothing);
    expect(find.byKey(const Key('dc-input')), findsOneWidget);
  });

  testWidgets('jawaban kosong: usaha non-demo tanpa badge, usaha demo tetap Data Demo', (t) async {
    var demo = false;
    final m = Api(onAsk: (_) => {..._reply('a1', 'Belum ada data penjualan.', refs: [], empty: true), if (demo) 'origin': 'Data Demo'});
    await _open(t, m);
    await _ask(t, 'Berapa total penjualan?');
    expect(find.text('Unggah data penjualan'), findsOneWidget);
    expect(find.byType(OriginLabel), findsNothing);
    expect(find.text('Data Aktual'), findsNothing);
    demo = true;
    await _ask(t, 'Berapa total penjualan lagi?');
    expect(find.text('Data Demo'), findsOneWidget);
  });

  testWidgets('ref prediksi: badge dan panel sumber berlabel Perkiraan, tidak pernah Data Aktual', (t) async {
    final fc = {'n': 1, 'id': 'r1', 'kind': 'prediksi', 'label': 'Prediksi · 5–11 Des', 'origin': 'Data Aktual', 'period': {'from': '2026-12-05', 'to': '2026-12-11'}, 'rows_count': 7};
    final m = Api(onAsk: (_) => _reply('a1', 'Prediksi penjualan 5–11 Des: total 300 bungkus.', refs: [fc]))..refKind = 'prediksi';
    await _open(t, m);
    await _ask(t, 'Berapa prediksi 7 hari ke depan?');
    expect(find.text('Perkiraan'), findsOneWidget);
    expect(find.text('Data Aktual'), findsNothing);
    await t.tap(find.text('Prediksi · 5–11 Des'));
    await _settle(t);
    expect(find.text('Sumber: Penjualan harian · 1–7 Des'), findsOneWidget);
    expect(find.text('Data Aktual'), findsNothing);
    expect(find.text('Perkiraan'), findsWidgets);
  });

  testWidgets('layar lebar: sumber terbuka di samping jawaban', (t) async {
    final m = Api(onAsk: (_) => _reply('a1', total));
    await _open(t, m, w: 1440);
    await _ask(t, 'Total minggu lalu?');
    await t.tap(find.text('Penjualan harian · 1–7 Des'));
    await _settle(t);
    expect(find.text('Sumber: Penjualan harian · 1–7 Des'), findsOneWidget);
    expect(find.text(total), findsOneWidget); // answer stays visible beside the panel
  });

  testWidgets('ai_status gagal: angka dan sumber tetap, Coba lagi memanggil explain, penjelasan muncul, angka tidak berubah', (t) async {
    final m = Api(onAsk: (_) => _reply('a1', 'Total penjualan 7 hari: 84 bungkus.', status: 'gagal'));
    await _open(t, m);
    await _ask(t, 'Total?');
    expect(find.text('Total penjualan 7 hari: 84 bungkus.'), findsOneWidget);
    expect(find.text('Penjelasan AI belum tersedia'), findsOneWidget);
    expect(find.text('Penjualan harian · 1–7 Des'), findsOneWidget);
    await t.tap(find.text('Coba lagi'));
    await _settle(t);
    expect(m.explains.length, 1);
    expect(find.text('Penjualan naik di akhir pekan.'), findsOneWidget);
    expect(find.text('Total penjualan 7 hari: 84 bungkus.'), findsOneWidget);
    expect(find.text('Penjelasan AI belum tersedia'), findsNothing);
    expect(find.text('Coba lagi'), findsNothing);
  });

  testWidgets('explain 429: waktu reset ditampilkan, angka tetap', (t) async {
    final m = Api(onAsk: (_) => _reply('a1', 'Total: 84 bungkus.', status: 'gagal'), explainStatus: 429);
    await _open(t, m);
    await _ask(t, 'Total?');
    await t.tap(find.text('Coba lagi'));
    await _settle(t);
    expect(find.textContaining('Batas pertanyaan hari ini tercapai. Coba lagi setelah'), findsOneWidget);
    expect(find.text('Total: 84 bungkus.'), findsOneWidget);
  });

  testWidgets('empty: tombol Unggah data penjualan membuka Hubungkan Data', (t) async {
    final m = Api(onAsk: (_) => _reply('a1', 'Belum ada data penjualan untuk produk ini.', empty: true, refs: []));
    await _open(t, m);
    await _ask(t, 'Total?');
    expect(find.text('Unggah data penjualan'), findsOneWidget);
    await t.tap(find.text('Unggah data penjualan'));
    await _settle(t);
    expect(find.byType(ConnectDataScreen), findsOneWidget);
  });

  testWidgets('dibuka dari prediksi: POST memuat period; setelah chip dihapus tidak dikirim', (t) async {
    final m = Api(onAsk: (_) => _reply('a1', total));
    await _open(t, m, period: ('2026-12-05', '2026-12-11'));
    expect(find.text('Periode: 5–11 Des'), findsOneWidget);
    await _ask(t, 'Total?');
    expect((jsonDecode(m.asks.last.body) as Map)['period'], {'from': '2026-12-05', 'to': '2026-12-11'});
    await t.tap(find.byTooltip('Hapus periode'));
    await _settle(t);
    expect(find.textContaining('Periode:'), findsNothing);
    await _ask(t, 'Total lagi?');
    expect((jsonDecode(m.asks.last.body) as Map).containsKey('period'), isFalse);
  });

  testWidgets('galat jaringan saat kirim: teks tetap di kolom, pesan singkat tanpa JSON/UUID; kirim ulang memakai kunci yang sama', (t) async {
    var fail = true;
    final m = Api(onAsk: (_) => _reply('a1', total));
    final inner = m.client;
    final a = _app(m);
    final failing = MockClient((r) async {
      if (fail && r.method == 'POST') throw http.ClientException('offline');
      return inner.send(http.Request(r.method, r.url)..headers.addAll(r.headers)..body = r.body).then(http.Response.fromStream);
    });
    a.api.token = 't';
    t.view.physicalSize = const Size(390, 900);
    t.view.devicePixelRatio = 1;
    addTearDown(t.view.reset);
    final app = AppState(api: ApiClient(client: failing, baseUrl: 'http://t'), store: MemoryStore())..api.token = 't';
    app.business = a.business;
    app.businesses = a.businesses;
    app.products = a.products;
    await t.pumpWidget(AppScope(state: app, child: MaterialApp(navigatorKey: rootNavigatorKey, theme: buildTheme(), home: DataChatScreen(product: app.products.first))));
    await _settle(t);
    await _ask(t, 'Total?');
    expect(find.textContaining('Tidak dapat terhubung ke server'), findsOneWidget);
    expect(t.widget<TextField>(find.byKey(const Key('dc-input'))).controller!.text, 'Total?');
    expect(find.textContaining('{'), findsNothing);
    fail = false;
    await t.tap(find.byKey(const Key('dc-send')));
    await _settle(t);
    expect(find.text(total), findsOneWidget);
    expect(m.asks.length, 1);
  });

  testWidgets('kutipan ulasan ditampilkan persis dalam tanda kutip', (t) async {
    const q = 'Rasanya enak tapi kemasannya sobek, harga 12 ribu!';
    final m = Api(onAsk: (_) => _reply('a1', '2 ulasan pada periode ini.', quotes: [{'n': 1, 'review_id': 'x', 'date': '2026-12-02', 'text': q}]));
    await _open(t, m);
    await _ask(t, 'Apa yang paling sering dikeluhkan pelanggan?');
    expect(find.text('"$q"'), findsOneWidget);
  });

  testWidgets('riwayat data-chat hanya di layar ini: tidak tampil dan tidak diminta oleh Chat persona/Konsultasi', (t) async {
    final m = Api(history: [
      {'message_id': 'q0', 'role': 'user', 'kind': 'pertanyaan', 'content': 'Pertanyaan data lama'},
      _reply('a0', 'Jawaban angka lama'),
    ]);
    await _open(t, m);
    expect(find.text('Pertanyaan data lama'), findsOneWidget);
    expect(find.text('Jawaban angka lama'), findsOneWidget);
    m.gets.clear();
    final a = _app(m);
    await t.pumpWidget(AppScope(state: a, child: MaterialApp(navigatorKey: rootNavigatorKey, theme: buildTheme(), home: const ChatScreen(productId: 'p1', consult: true))));
    await _settle(t);
    expect(find.text('Pertanyaan data lama'), findsNothing);
    expect(find.text('Jawaban angka lama'), findsNothing);
    expect(m.gets.where((p) => p.contains('data-chat')), isEmpty);
  });
}
