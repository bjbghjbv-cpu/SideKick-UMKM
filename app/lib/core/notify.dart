import 'notify_stub.dart' if (dart.library.js_interop) 'notify_web.dart';

/// Browser notifications only; no push service. `request()` must be called from an owner's tap (the browser asks then).
abstract class Notifier {
  bool get supported;

  /// 'granted' | 'denied' | 'default' | 'unsupported'
  String get permission;
  Future<String> request();
  void show(String title, String body, void Function() onTap);
}

Notifier platformNotifier() => createNotifier();

/// Android and tests: there is no browser Notification API, so the app says so instead of pretending.
class UnsupportedNotifier implements Notifier {
  @override
  bool get supported => false;
  @override
  String get permission => 'unsupported';
  @override
  Future<String> request() async => 'unsupported';
  @override
  void show(String title, String body, void Function() onTap) {}
}
