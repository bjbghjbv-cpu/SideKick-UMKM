import 'package:material_ui/material_ui.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:sidekick_app/core/theme.dart';
import 'package:sidekick_app/ui/widgets.dart';

void main() {
  testWidgets('LabeledField gives the text field its own accessible name', (tester) async {
    final h = tester.ensureSemantics();
    final c = TextEditingController();
    await tester.pumpWidget(MaterialApp(theme: buildTheme(), home: Scaffold(body: LabeledField(label: 'Minimal peserta', controller: c))));
    expect(tester.getSemantics(find.byType(TextField)).label, contains('Minimal peserta'));
    h.dispose();
  });
}
