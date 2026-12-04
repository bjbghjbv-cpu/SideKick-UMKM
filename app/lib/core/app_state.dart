import 'package:flutter/widgets.dart';

import 'api.dart';
import 'daily.dart';
import 'notify.dart';
import 'models.dart';
import 'quota.dart';
import 'storage.dart';

enum AuthStatus { loading, offline, unauth, authed }

class AppState extends ChangeNotifier {
  AppState({required this.api, required this.store, Notifier? notifier}) : notifier = notifier ?? platformNotifier();
  final ApiClient api;
  final KeyValueStore store;
  final Notifier notifier;

  /// F13: per-user preference (default off). A browser notification is only shown when it is on AND the browser granted it.
  bool notificationsEnabled = false;

  /// Set by the signed-in shell: a notification or an action card opens the product and tab it belongs to.
  void Function(DailyAction)? openAction;

  /// Turns the preference on only after the browser granted permission (asked here, on the owner's tap). Returns a
  /// plain-language note when it could not be turned on.
  Future<String?> setNotifications(bool on) async {
    if (on) {
      if (!notifier.supported) return 'Notifikasi belum tersedia di perangkat ini. Ringkasan tetap bisa dibuka dari Beranda.';
      final p = notifier.permission == 'granted' ? 'granted' : await notifier.request();
      if (p != 'granted') return 'Izin notifikasi tidak diberikan browser, jadi pengingat tetap mati. Ubah izin situs di browser bila ingin menyalakannya.';
    }
    try {
      await api.put('/me/preferences', body: {'notifications_enabled': on});
    } on ApiException catch (e) {
      return e.message;
    } on NetworkFailure {
      return 'Pengaturan belum tersimpan. Periksa koneksi lalu coba lagi.';
    }
    notificationsEnabled = on;
    notifyListeners();
    return null;
  }

  /// Once per local day and business, after the summary loaded: opens the first action's product and evidence.
  Future<void> maybeNotifyDaily(DailyCtl d) async {
    if (!notificationsEnabled || notifier.permission != 'granted' || d.actions.isEmpty) return;
    final key = 'notified:${business?.id}';
    if (await store.read(key) == d.date) return;
    await store.write(key, d.date);
    final first = d.actions.first;
    notifier.show('SIDEKICK', 'Ringkasan Harian: ${d.actions.length} tindakan utama', () => openAction?.call(first));
  }

  AuthStatus status = AuthStatus.loading;
  bool introSeen = false;
  String? ownerName, email;
  Business? business;
  List<Business> businesses = [];
  List<Product> products = [];
  String? activeProductId;
  bool productsFailed = false;

  /// Mascot greeting: played at most once per app session (rebuilds and revisits never replay it).
  bool _greeted = false;
  int greetCount = 0;
  bool consumeGreeting() {
    if (_greeted) return false;
    _greeted = true;
    greetCount++;
    return true;
  }

  Product? get activeProduct {
    for (final p in products) {
      if (p.id == activeProductId) return p;
    }
    return products.isEmpty ? null : products.first;
  }

  Future<void> bootstrap() async {
    introSeen = await store.read('intro_seen') == '1';
    _savedBusinessId = await store.read('business_id');
    final t = await store.read('token');
    if (t == null) return _set(AuthStatus.unauth);
    api.token = t;
    await _restore();
  }

  Future<void> _restore() async {
    _set(AuthStatus.loading);
    try {
      _applyUser(await api.get('/me'));
      await refreshProducts();
      _set(AuthStatus.authed);
    } on NetworkFailure {
      _set(AuthStatus.offline);
    } on ApiException catch (e) {
      if (e.status == 401) await _clear();
      _set(e.status == 401 ? AuthStatus.unauth : AuthStatus.offline);
    }
  }

  Future<void> retryBootstrap() => api.token == null ? bootstrap() : _restore();

  Future<void> markIntroSeen() async {
    introSeen = true;
    await store.write('intro_seen', '1');
    notifyListeners();
  }

  void _applyUser(Map<String, dynamic> j) {
    final u = j['user'] as Map<String, dynamic>;
    ownerName = u['owner_name'];
    email = u['email'];
    notificationsEnabled = u['notifications_enabled'] == true;
    businesses = [for (final b in (j['businesses'] as List)) Business.fromJson(b)];
    final keep = businesses.where((b) => b.id == _savedBusinessId);
    business = businesses.isEmpty ? null : (keep.isNotEmpty ? keep.first : businesses.first);
  }

  String? _savedBusinessId;

  /// Smallest workspace switch: swaps business, drops every per-product cache, reloads products.
  Future<void> switchBusiness(String id) async {
    final b = businesses.where((x) => x.id == id);
    if (b.isEmpty || business?.id == id) return;
    business = b.first;
    _savedBusinessId = id;
    await store.write('business_id', id);
    _resetBusinessState();
    notifyListeners();
    try {
      await refreshProducts(silent: true);
    } catch (_) {}
  }

  void _resetBusinessState() {
    products = [];
    activeProductId = null;
    versionChoice.clear();
    quota = null;
    for (final c in _cache.values) {
      if (c is Closable) c.close();
    }
    _cache.clear();
  }

  /// Per-session controllers (analysis runs, chats) so leaving a screen never restarts or replays anything.
  final Map<String, Object> _cache = {};
  T cached<T extends Object>(String key, T Function() make) => _cache.putIfAbsent(key, make) as T;

  /// Version the owner is looking at, per product (default: latest).
  final Map<String, int> versionChoice = {};
  int versionNoFor(Product p) {
    final v = versionChoice[p.id];
    return v != null && p.versionNos.contains(v) ? v : p.latest.versionNo;
  }

  /// After an edit, a new version or a delete: drop every cached controller of this product (analysis, chat, review,
  /// compare ...) so nothing keeps showing the content or results of the old state. Listening screens rebuild with fresh ones.
  void invalidateProduct(String productId) {
    final gone = [for (final k in _cache.keys) if (k.split('/').length > 2 && k.split('/')[2] == productId) k];
    for (final k in gone) {
      final c = _cache.remove(k);
      if (c is Closable) c.close();
    }
    notifyListeners();
  }

  void chooseVersion(String productId, int no) {
    versionChoice[productId] = no;
    notifyListeners();
  }

  Quota? quota;
  Future<void> refreshQuota() async {
    final b = business;
    if (b == null) return;
    try {
      quota = Quota.fromJson(await api.get('/businesses/${b.id}/chat-quota'));
      notifyListeners();
    } on NetworkFailure {
      // keep the last known value
    } on ApiException {
      // keep the last known value
    }
  }

  void setQuota(Quota q) {
    quota = q;
    notifyListeners();
  }

  Future<Map<String, dynamic>> login(String email, String password) async {
    final j = await api.post('/auth/login', body: {'email': email, 'password': password}) as Map<String, dynamic>;
    await _enter(j);
    return j;
  }

  Future<void> register(Map<String, dynamic> body) async {
    final j = await api.post('/auth/register', body: body) as Map<String, dynamic>;
    await _enter(j);
  }

  Future<void> _enter(Map<String, dynamic> j) async {
    api.token = j['token'];
    await store.write('token', api.token!);
    _applyUser(j);
    await refreshProducts(silent: true);
    _set(AuthStatus.authed);
  }

  Future<void> refreshProducts({bool silent = false}) async {
    final b = business;
    if (b == null) return;
    // The owner may switch workspace while this is in flight: a late answer for the old one is dropped.
    bool stale() => business?.id != b.id;
    try {
      final j = await api.get('/businesses/${b.id}/products');
      if (stale()) return;
      final list = [for (final p in (j['products'] as List)) Product.fromJson(p)];
      final fresh = Business.fromJson(await api.get('/businesses/${b.id}'));
      if (stale()) return;
      products = list;
      productsFailed = false;
      business = fresh;
    } on NetworkFailure {
      if (stale()) return;
      productsFailed = true;
      if (!silent) rethrow;
    }
    notifyListeners();
  }

  void selectProduct(String id) {
    activeProductId = id;
    notifyListeners();
  }

  Future<void> logout() async {
    try {
      await api.post('/auth/logout');
    } catch (_) {}
    await _clear();
    _set(AuthStatus.unauth);
  }

  Future<void> _clear() async {
    api.token = null;
    business = null;
    businesses = [];
    _resetBusinessState();
    await store.delete('business_id');
    _savedBusinessId = null;
    ownerName = null;
    email = null;
    notificationsEnabled = false;
    productsFailed = false;
    await store.delete('token');
  }

  void _set(AuthStatus s) {
    status = s;
    notifyListeners();
  }
}

class AppScope extends InheritedNotifier<AppState> {
  const AppScope({super.key, required AppState state, required super.child}) : super(notifier: state);
  static AppState of(BuildContext c) => c.dependOnInheritedWidgetOfExactType<AppScope>()!.notifier!;
  static AppState read(BuildContext c) => c.getInheritedWidgetOfExactType<AppScope>()!.notifier!;
}
