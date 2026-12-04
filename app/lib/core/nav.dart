import 'package:material_ui/material_ui.dart';

final rootNavigatorKey = GlobalKey<NavigatorState>();

/// Lets 02.5 reload when the owner returns from analysis or the revision screen.
final routeObserver = RouteObserver<ModalRoute<void>>();
