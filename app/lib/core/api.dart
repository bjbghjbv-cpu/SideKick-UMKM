import 'dart:convert';
import 'dart:math';

import 'package:http/http.dart' as http;

/// Base URL. Android emulator: --dart-define=API_BASE_URL=http://10.0.2.2:8000
const apiBaseUrl =
    String.fromEnvironment('API_BASE_URL', defaultValue: 'http://127.0.0.1:8000');

/// A base starting with "/" (same-origin deploy, e.g. "/api") resolves against the page origin;
/// absolute URLs pass through. Trailing slashes are dropped so `$base$path` never doubles them.
String resolveApiBase(String base, {Uri? origin}) {
  var b = base.endsWith('/') ? base.substring(0, base.length - 1) : base;
  if (b.startsWith('/')) b = '${(origin ?? Uri.base).origin}$b';
  return b;
}

/// Server answered with an error status.
class ApiException implements Exception {
  ApiException(this.status, this.message, {this.fieldErrors = const {}, this.code, this.extra = const {}});
  final int status;
  final String message;
  final Map<String, String> fieldErrors;
  final String? code;
  final Map<String, dynamic> extra;
  @override
  String toString() => 'ApiException($status, $message)';
}

/// No usable answer (offline, timeout, server down). Input must be kept and retry offered.
class NetworkFailure implements Exception {
  const NetworkFailure();
  @override
  String toString() => 'NetworkFailure';
}

String newIdempotencyKey() {
  final r = Random.secure();
  return List.generate(16, (_) => r.nextInt(256).toRadixString(16).padLeft(2, '0')).join();
}

class ApiClient {
  ApiClient({http.Client? client, String baseUrl = apiBaseUrl})
      : baseUrl = resolveApiBase(baseUrl),
        _http = client ?? http.Client();
  final http.Client _http;
  final String baseUrl;
  String? token;

  Future<dynamic> send(String method, String path,
      {Object? body, Map<String, String>? query, Map<String, String>? headers, String? rawBody, bool asText = false}) async {
    final uri = Uri.parse('$baseUrl$path').replace(queryParameters: query);
    final req = http.Request(method, uri);
    req.headers['Content-Type'] = 'application/json';
    if (token != null) req.headers['Authorization'] = 'Bearer $token';
    if (headers != null) req.headers.addAll(headers);
    if (body != null) req.body = jsonEncode(body);
    if (rawBody != null) req.body = rawBody; // CSV text: the caller sets Content-Type
    http.Response res;
    try {
      res = await http.Response.fromStream(await _http.send(req).timeout(const Duration(seconds: 15)));
    } catch (_) {
      throw const NetworkFailure();
    }
    final text = utf8.decode(res.bodyBytes);
    dynamic data;
    if (asText && res.statusCode < 400) return text;
    try {
      data = text.isEmpty ? null : jsonDecode(text);
    } catch (_) {
      data = null;
    }
    if (res.statusCode >= 400) {
      final m = data is Map<String, dynamic> ? data : <String, dynamic>{};
      final fe = <String, String>{};
      for (final e in (m['errors'] as List? ?? const [])) {
        fe.putIfAbsent('${e['field']}', () => '${e['message']}');
      }
      throw ApiException(res.statusCode,
          (m['message'] as String?) ?? (fe.isNotEmpty ? 'Periksa kembali isian yang ditandai.' : 'Terjadi kesalahan (${res.statusCode}).'),
          fieldErrors: fe, code: m['code'] as String?, extra: m);
    }
    return data;
  }

  Future<dynamic> get(String p, {Map<String, String>? query}) => send('GET', p, query: query);
  Future<dynamic> post(String p, {Object? body, Map<String, String>? headers}) => send('POST', p, body: body, headers: headers);
  Future<dynamic> patch(String p, {Object? body}) => send('PATCH', p, body: body);
  Future<dynamic> put(String p, {Object? body, Map<String, String>? query}) => send('PUT', p, body: body, query: query);
}
