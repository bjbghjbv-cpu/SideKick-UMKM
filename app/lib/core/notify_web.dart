import 'dart:js_interop';
import 'dart:js_interop_unsafe';

import 'notify.dart';

extension type _Notification._(JSObject _) implements JSObject {
  external _Notification(String title, JSObject options);
  external set onclick(JSFunction? f);
  external void close();
}

class _WebNotifier implements Notifier {
  JSObject? get _ctor => globalContext.has('Notification') ? globalContext['Notification'] as JSObject? : null;

  @override
  bool get supported => _ctor != null;

  @override
  String get permission => _ctor == null ? 'unsupported' : (_ctor!['permission'] as JSString).toDart;

  @override
  Future<String> request() async {
    final c = _ctor;
    if (c == null) return 'unsupported';
    final r = await (c.callMethod('requestPermission'.toJS) as JSPromise<JSString>).toDart;
    return r.toDart;
  }

  @override
  void show(String title, String body, void Function() onTap) {
    if (permission != 'granted') return;
    final n = _Notification(title, {'body': body}.jsify() as JSObject);
    n.onclick = (() {
      onTap();
      n.close();
    }).toJS;
  }
}

Notifier createNotifier() => _WebNotifier();
