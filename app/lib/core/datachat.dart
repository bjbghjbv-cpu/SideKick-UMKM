import 'package:flutter/widgets.dart';

import 'analysis.dart' show Json;
import 'api.dart';
import 'app_state.dart';
import 'quota.dart' show Closable;

/// "Tanya Data Usaha" history of ONE product (V2 API). Separate from persona chat and Konsultasi; the draft lives here so
/// leaving the screen or opening a source never loses it.
class DataChatCtl extends ChangeNotifier implements Closable {
  DataChatCtl(this.app, this.productId);
  final AppState app;
  final String productId;
  final draft = TextEditingController();
  List<Json> messages = [];
  bool loaded = false, sending = false, loadFailed = false;
  String? error;
  final Set<String> explaining = {};
  final Map<String, String> explainError = {};
  int replies = 0; // grows once per NEW reply (drives one mascot gesture); a reload never bumps it
  bool _closed = false;
  String? _key, _keyId; // one Idempotency-Key per (text, period) until it succeeds: a repeat after a lost reply replays

  String get _path => '/businesses/${app.business!.id}/products/$productId/data-chat';

  @override
  void notifyListeners() {
    if (!_closed) super.notifyListeners();
  }

  @override
  void close() {
    _closed = true;
  }

  Future<void> load() async {
    if (loaded) return;
    loadFailed = false;
    try {
      final j = await app.api.get(_path) as Json;
      messages = [for (final m in (j['messages'] as List)) m as Json];
      loaded = true;
    } on NetworkFailure {
      loadFailed = true;
      error = 'Riwayat belum dapat dimuat. Periksa koneksi.';
    } on ApiException catch (e) {
      loadFailed = true;
      error = e.message;
    }
    notifyListeners();
  }

  bool get canSend => !sending && draft.text.trim().isNotEmpty;

  Future<void> send({(String, String)? period}) async {
    final text = draft.text.trim();
    if (sending || text.isEmpty) return;
    sending = true;
    error = null;
    notifyListeners();
    try {
      final id = '$text|${period?.$1}|${period?.$2}';
      if (_keyId != id) {
        _keyId = id;
        _key = newIdempotencyKey();
      }
      final j = await app.api.post('$_path/messages',
          body: {'message': text, if (period != null) 'period': {'from': period.$1, 'to': period.$2}}, headers: {'Idempotency-Key': _key!}) as Json;
      _key = _keyId = null;
      final fresh = j['replayed'] != true;
      messages = [...messages, j['user_message'] as Json, j['reply'] as Json];
      if (fresh) replies++;
      if (draft.text.trim() == text) draft.clear();
    } on NetworkFailure {
      error = 'Tidak dapat terhubung ke server. Pertanyaanmu tetap di kolom; kirim lagi setelah koneksi pulih.';
    } on ApiException catch (e) {
      error = e.status >= 500 ? 'Jawaban belum dapat dibuat. Pertanyaanmu tetap di kolom; coba lagi sebentar lagi.' : e.message;
    }
    sending = false;
    notifyListeners();
  }

  /// "Coba lagi" on a failed explanation: only the model part is repeated; the numbers stay as they were.
  Future<void> explain(String id) async {
    if (!explaining.add(id)) return;
    explainError.remove(id);
    notifyListeners();
    try {
      final j = await app.api.post('$_path/messages/$id/explain') as Json;
      final r = j['reply'] as Json;
      messages = [for (final m in messages) m['message_id'] == id ? r : m];
      if (r['ai_status'] == 'ok') replies++;
    } on NetworkFailure {
      explainError[id] = 'Tidak dapat terhubung ke server. Coba lagi.';
    } on ApiException catch (e) {
      final reset = e.extra['reset_at'] as String?;
      explainError[id] = e.status == 429 && reset != null ? 'Batas pertanyaan hari ini tercapai. Coba lagi setelah ${resetText(reset)}.' : (e.status >= 500 ? 'Penjelasan belum dapat dibuat. Coba lagi sebentar lagi.' : e.message);
    }
    explaining.remove(id);
    notifyListeners();
  }

  static String resetText(String iso) {
    final r = DateTime.parse(iso).toLocal();
    String two(int n) => n.toString().padLeft(2, '0');
    return '${r.day}/${r.month} ${two(r.hour)}.${two(r.minute)}';
  }
}

DataChatCtl dataChatFor(AppState app, String productId) => app.cached('${app.business!.id}/dc/$productId', () => DataChatCtl(app, productId));
