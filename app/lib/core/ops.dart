import 'dart:async';

import 'package:flutter/widgets.dart';

import 'analysis.dart' show Json;
import 'api.dart';
import 'app_state.dart';
import 'quota.dart';

/// F10-F12 state of one product (03.3 Prediksi Permintaan, 03.4 Simulasi). Numbers come from the API only:
/// the app never calculates a forecast, plan or profit itself. Cached per product, so leaving and returning
/// to the tab resumes the same view.
class OpsCtl extends ChangeNotifier implements Closable {
  OpsCtl(this.app, this.productId, {this.pollEvery = const Duration(seconds: 2)});
  final AppState app;
  final String productId;
  Duration pollEvery;

  String? variant; // null = sales recorded without a variant
  int window = 7;
  Json? sales;
  List<Json> forecasts = [], scenarios = [];
  bool loaded = false, busy = false, refreshing = false;
  String? loadError, actionError;

  // 03.4
  Json? calc; // last POST whatif/calculate result (not saved)
  Json? calcInput; // body that produced [calc]
  Json? openScenario; // saved scenario being viewed
  String? calcError;
  Map<String, String> calcFieldErrors = {};
  bool calculating = false, saving = false;
  // 03.4 dampak kenaikan harga per unit (POST ops/whatif/price-increase): numbers come from the API only
  Json? impact;
  int? impactIncrease; // the increase [impact] was calculated for
  String? impactError, explanation, explainReason;
  bool impacting = false, explaining = false;
  final interps = <String, Json>{}; // "skenario:id" / "rencana:id" -> interpretation
  final interpBusy = <String>{};
  final interpError = <String, String>{};
  bool _closed = false;

  String get _p => '/businesses/${app.business!.id}/products/$productId';
  Map<String, String> get _vq => {'variant': ?variant};

  @override
  void notifyListeners() {
    if (!_closed) super.notifyListeners();
  }

  @override
  void close() => _closed = true;

  String _msg(Object e) => e is ApiException ? e.message : 'Tidak dapat terhubung ke server. Data terakhir tetap ditampilkan; coba lagi.';

  Future<void> load() async {
    loadError = null;
    refreshing = true;
    notifyListeners();
    try {
      sales = await app.api.get('$_p/ops/sales', query: {..._vq, 'window': '$window'}) as Json;
      forecasts = [for (final x in ((await app.api.get('$_p/ops/forecasts', query: _vq)) as Json)['forecasts'] as List) x as Json];
      loaded = true;
    } on NetworkFailure catch (e) {
      loadError = _msg(e);
    } on ApiException catch (e) {
      loadError = _msg(e);
    }
    refreshing = false;
    notifyListeners();
  }

  Future<void> loadScenarios() async {
    try {
      scenarios = [for (final x in ((await app.api.get('$_p/ops/scenarios')) as Json)['scenarios'] as List) x as Json];
    } on NetworkFailure catch (e) {
      calcError = _msg(e);
    } on ApiException catch (e) {
      calcError = _msg(e);
    }
    notifyListeners();
  }

  Future<void> setWindow(int w) {
    window = w;
    return load();
  }

  Future<void> setVariant(String? v) {
    variant = v;
    impact = null;
    impactError = explanation = explainReason = null;
    return load();
  }

  Future<bool> _act(Future<void> Function() f) async {
    if (busy) return false;
    busy = true;
    actionError = null;
    notifyListeners();
    var ok = true;
    try {
      await f();
    } on NetworkFailure catch (e) {
      actionError = _msg(e);
      ok = false;
    } on ApiException catch (e) {
      actionError = _msg(e);
      ok = false;
    }
    busy = false;
    if (ok) await load();
    notifyListeners();
    return ok;
  }

  /// Stores a forecast (the API refuses when the series is not eligible).
  Future<bool> storeForecast() => _act(() => app.api.post('$_p/ops/forecasts', body: {if (variant != null) 'variant': variant, 'horizon': 7}));

  // ---- 03.4 ----
  Map<String, dynamic> _inc(int increase) => {'increase': increase, if (variant != null) 'variant': variant};

  Future<void> simulate(int increase) async {
    impacting = true;
    impactError = explanation = explainReason = null;
    notifyListeners();
    try {
      impact = await app.api.post('$_p/ops/whatif/price-increase', body: _inc(increase)) as Json;
      impactIncrease = increase;
    } on ApiException catch (e) {
      impactError = e.message;
      impact = null;
    } on NetworkFailure catch (e) {
      impactError = _msg(e);
    }
    impacting = false;
    notifyListeners();
  }

  /// Optional AI wording of the computed numbers. A failure keeps the numbers and only explains why there is no text.
  Future<void> explain(int increase) async {
    explaining = true;
    explanation = explainReason = null;
    notifyListeners();
    try {
      final j = await app.api.post('$_p/ops/whatif/price-increase/explain', body: _inc(increase)) as Json;
      explanation = j['explanation'] as String?;
      explainReason = j['reason'] as String?;
    } on ApiException catch (e) {
      explainReason = e.message;
    } on NetworkFailure catch (e) {
      explainReason = _msg(e);
    }
    explaining = false;
    notifyListeners();
  }

  Future<void> calculate(Json body) async {
    calculating = true;
    calcError = null;
    calcFieldErrors = {};
    openScenario = null;
    notifyListeners();
    try {
      calc = await app.api.post('$_p/ops/whatif/calculate', body: body) as Json;
      calcInput = body;
    } on ApiException catch (e) {
      calcError = e.message;
      calcFieldErrors = e.fieldErrors;
      calc = null;
    } on NetworkFailure catch (e) {
      calcError = _msg(e);
    }
    calculating = false;
    notifyListeners();
  }

  /// Saves the calculated scenario. The product's active price is never touched (API guarantees it).
  Future<void> save() async {
    final body = calcInput;
    if (body == null || saving) return;
    saving = true;
    calcError = null;
    notifyListeners();
    try {
      openScenario = await app.api.post('$_p/ops/scenarios', body: body) as Json;
      await loadScenarios();
    } on ApiException catch (e) {
      calcError = e.message;
    } on NetworkFailure catch (e) {
      calcError = _msg(e);
    }
    saving = false;
    notifyListeners();
  }

  Future<void> open(Json s) async {
    openScenario = s;
    calc = null;
    notifyListeners();
    await loadInterp('skenario', '${s['scenario_id']}');
  }

  Future<void> revise(String id, Json changes) async {
    saving = true;
    calcError = null;
    notifyListeners();
    try {
      openScenario = await app.api.post('$_p/ops/scenarios/$id/revise', body: changes) as Json;
      await loadScenarios();
      // the old interpretation stays, now marked stale by the API
      await loadInterp('skenario', id);
    } on ApiException catch (e) {
      calcError = e.message;
    } on NetworkFailure catch (e) {
      calcError = _msg(e);
    }
    saving = false;
    notifyListeners();
  }

  static String key(String kind, String id) => '$kind:$id';

  String get _kindPath => 'ops';

  Future<void> loadInterp(String kind, String id) async {
    try {
      interps[key(kind, id)] = await app.api.get('$_p/$_kindPath/${kind == 'skenario' ? 'scenarios' : 'plans'}/$id/interpretation') as Json;
    } on ApiException catch (e) {
      if (e.code != 'no_run') interpError[key(kind, id)] = e.message;
    } on NetworkFailure catch (e) {
      interpError[key(kind, id)] = _msg(e);
    }
    notifyListeners();
  }

  /// "Tafsirkan" / "Tinjau": Reporting + Critic over the stored result. 503/provider failures are shown as they are.
  Future<void> interpret(String kind, String id) async {
    final k = key(kind, id);
    if (interpBusy.contains(k)) return;
    interpBusy.add(k);
    interpError.remove(k);
    notifyListeners();
    final path = '$_p/$_kindPath/${kind == 'skenario' ? 'scenarios' : 'plans'}/$id/interpretation';
    try {
      var j = await app.api.post(path, body: <String, dynamic>{}) as Json;
      interps[k] = j;
      for (var i = 0; i < 60 && j['status'] == 'berjalan' && !_closed; i++) {
        await Future<void>.delayed(pollEvery);
        j = await app.api.get(path) as Json;
        interps[k] = j;
        notifyListeners();
      }
    } on ApiException catch (e) {
      interpError[k] = e.status == 503 || e.code == 'provider_unavailable'
          ? 'Layanan tafsiran (Reporting dan Critic) belum dikonfigurasi di server. Angka tetap tersimpan dan tidak berubah.'
          : e.message;
    } on NetworkFailure catch (e) {
      interpError[k] = _msg(e);
    }
    interpBusy.remove(k);
    notifyListeners();
  }
}

OpsCtl opsCtl(AppState app, String productId) => app.cached('ops:${app.business!.id}:$productId', () => OpsCtl(app, productId));

/// "per bungkus" -> "bungkus"; "bulan" stays.
String unitName(String? u) => (u ?? '').trim().replaceFirst(RegExp(r'^per\s+', caseSensitive: false), '');

/// "1250000" -> "1.250.000", "10.50" -> "10,5" (Indonesian grouping, no trailing zeros).
String fmtQty(Object? v) {
  if (v == null) return '-';
  var s = '$v';
  if (s.contains('.')) s = s.replaceFirst(RegExp(r'0+$'), '').replaceFirst(RegExp(r'\.$'), '');
  final neg = s.startsWith('-');
  final parts = (neg ? s.substring(1) : s).split('.');
  final whole = parts[0].replaceAllMapped(RegExp(r'\B(?=(\d{3})+(?!\d))'), (_) => '.');
  return '${neg ? '-' : ''}$whole${parts.length > 1 ? ',${parts[1]}' : ''}';
}

/// "-10000" -> "-Rp10.000" (sign in front of Rp, never inside the number).
String rpSigned(Object? v) {
  if (v == null) return '-';
  final s = '$v';
  final f = fmtQty(s.startsWith('-') ? s.substring(1) : s);
  return '${s.startsWith('-') ? '-' : ''}Rp$f';
}

/// Parses an owner-typed number ("9.000", "9000", "0,5") into the plain decimal string the API takes; null when empty.
String? plainNumber(String raw) {
  final t = raw.trim();
  if (t.isEmpty) return null;
  final n = t.replaceAll('.', '').replaceAll(',', '.');
  return double.tryParse(n) == null ? '!' : n;
}

/// "2026-12-05" -> "5 Des 2026"; anything else is returned as it came.
String fmtDate(Object? iso) {
  const bln = ['Jan', 'Feb', 'Mar', 'Apr', 'Mei', 'Jun', 'Jul', 'Agu', 'Sep', 'Okt', 'Nov', 'Des'];
  final m = RegExp(r'^(\d{4})-(\d{2})-(\d{2})').firstMatch('${iso ?? ''}');
  if (m == null) return '${iso ?? '-'}';
  return '${int.parse(m[3]!)} ${bln[int.parse(m[2]!) - 1]} ${m[1]}';
}

/// Forecast units are counts: "346.22" -> "346". Raw values stay in the API response; only the display is rounded.
String fmtWhole(Object? v) {
  final d = double.tryParse('${v ?? ''}');
  return d == null ? fmtQty(v) : fmtQty(d.round().toString());
}
