import 'package:flutter_test/flutter_test.dart';
import 'package:sidekick_app/core/api.dart';

void main() {
  final origin = Uri.parse('https://sidekick.example.app/#/home');
  test('same-origin base resolves against the page origin', () {
    expect(resolveApiBase('/api', origin: origin), 'https://sidekick.example.app/api');
    expect(resolveApiBase('/api/', origin: origin), 'https://sidekick.example.app/api');
  });
  test('absolute base passes through, no double slash when joined with a path', () {
    expect(resolveApiBase('http://127.0.0.1:8000', origin: origin), 'http://127.0.0.1:8000');
    final joined = '${resolveApiBase('/api/', origin: origin)}/health';
    expect(joined, 'https://sidekick.example.app/api/health');
    expect(joined.contains('/api/api'), isFalse);
  });
}
