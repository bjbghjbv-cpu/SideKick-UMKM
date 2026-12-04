import 'package:flutter/widgets.dart';

import 'analysis.dart' show Json;
import 'api.dart';
import 'app_state.dart';
import 'quota.dart';

/// F14 account side: the active plan is read from the business (server truth); Kemitraan links are listed and changed here.
/// Every number comes from the API. Nothing is computed from review text: a mentor only receives counts and states.
class AccountCtl extends ChangeNotifier implements Closable {
  AccountCtl(this.app, this.businessId);
  final AppState app;
  final String businessId;

  List<Json> invitations = []; // invitations to me (owner side), status diundang
  List<Json> partners = []; // active consents on this business
  List<Json> sent = []; // mentor side: my invitations
  List<Json> mentees = []; // mentor side: reports
  bool loaded = false, loading = false, busy = false;
  String? error, mentorError;
  bool _closed = false;

  List<Json> _list(dynamic j, String k) => [for (final x in ((j as Json)[k] as List)) x as Json];

  Future<void> load() async {
    if (loading) return;
    loading = true;
    error = null;
    notifyListeners();
    try {
      invitations = _list(await app.api.get('/me/partner-invitations'), 'invitations');
      partners = _list(await app.api.get('/businesses/$businessId/partners'), 'partners');
      mentorError = null;
      if (app.business?.isKemitraan ?? false) {
        try {
          sent = _list(await app.api.get('/partner/invitations'), 'invitations');
          mentees = _list(await app.api.get('/partner/mentees'), 'mentees');
        } on ApiException catch (e) {
          mentorError = e.message;
        }
      }
      loaded = true;
    } on NetworkFailure {
      error = 'Belum bisa memuat. Periksa koneksi lalu coba lagi.';
    } on ApiException catch (e) {
      error = e.message;
    }
    loading = false;
    if (!_closed) notifyListeners();
  }

  Future<bool> _act(String method, String path, {Json? body}) async {
    busy = true;
    error = null;
    notifyListeners();
    var ok = false;
    try {
      await app.api.send(method, path, body: body);
      ok = true;
    } on NetworkFailure {
      error = 'Belum tersimpan. Periksa koneksi lalu coba lagi.';
    } on ApiException catch (e) {
      error = e.message;
    }
    busy = false;
    if (ok) {
      loading = false;
      await load();
    } else if (!_closed) {
      notifyListeners();
    }
    return ok;
  }

  Future<bool> accept(String id) => _act('POST', '/businesses/$businessId/partners/$id/accept');
  Future<bool> decline(String id) => _act('POST', '/me/partner-invitations/$id/decline');
  Future<bool> revoke(String id) => _act('POST', '/businesses/$businessId/partners/$id/revoke');
  Future<bool> invite(String email) => _act('POST', '/partner/invitations', body: {'email': email});
  Future<bool> cancelSent(String id) => _act('POST', '/partner/invitations/$id/revoke');

  @override
  void close() {
    _closed = true;
  }
}

AccountCtl accountCtl(AppState app) => app.cached('account:${app.business!.id}', () => AccountCtl(app, app.business!.id));

/// One line about the daily chat quota for the account screen.
String quotaText(Quota? q) {
  if (q == null) return 'Batas pertanyaan harian belum dimuat.';
  if (q.limit == null) return 'Pertanyaan chatbot tidak dibatasi pada paket ini.';
  return q.exhausted
      ? 'Batas ${q.limit} pertanyaan hari ini habis. Reset ${q.resetText} waktu setempat.'
      : 'Sisa ${q.remaining} dari ${q.limit} pertanyaan hari ini. Reset ${q.resetText} waktu setempat.';
}
