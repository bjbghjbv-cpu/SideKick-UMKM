import 'package:material_ui/material_ui.dart';

import 'core/api.dart';
import 'core/app_state.dart';
import 'core/nav.dart';
import 'core/storage.dart';
import 'core/theme.dart';
import 'screens/auth.dart';
import 'screens/home.dart';
import 'screens/intro.dart';
import 'screens/placeholders.dart';
import 'ui/mascot.dart';

void main() {
  final state = AppState(api: ApiClient(), store: SecureStore())..bootstrap();
  runApp(SidekickApp(state: state));
}

class SidekickApp extends StatelessWidget {
  const SidekickApp({super.key, required this.state});
  final AppState state;

  @override
  Widget build(BuildContext context) => AppScope(
        state: state,
        child: MaterialApp(
          title: 'SIDEKICK',
          debugShowCheckedModeBanner: false,
          navigatorKey: rootNavigatorKey,
          navigatorObservers: [routeObserver],
          theme: buildTheme(),
          locale: const Locale('id'),
          home: const _Root(),
        ),
      );
}

class _Root extends StatelessWidget {
  const _Root();
  @override
  Widget build(BuildContext context) {
    final app = AppScope.of(context);
    return switch (app.status) {
      AuthStatus.loading => const Scaffold(body: Center(child: Mascot(size: 120, state: MascotState.thinking))),
      AuthStatus.offline => NotBuilt(
          withFrame: false,
          title: 'Tidak dapat terhubung',
          message: 'Server SIDEKICK tidak merespons. Sesimu tetap aman; coba lagi setelah koneksi pulih.',
          action: app.retryBootstrap,
          actionLabel: 'Coba lagi',
        ).asScaffold(),
      AuthStatus.unauth => app.introSeen ? const LoginScreen() : const IntroScreen(),
      AuthStatus.authed => const Shell(),
    };
  }
}

extension on Widget {
  Widget asScaffold() => Scaffold(body: SafeArea(child: this));
}
