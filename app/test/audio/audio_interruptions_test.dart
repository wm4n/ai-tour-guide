import 'package:audio_session/audio_session.dart';
import 'package:buddy_tour/audio/audio_interruptions.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  test('losing the headphones means only the phone itself is left', () {
    expect(onlyPhoneSpeakers([AVAudioSessionPort.builtInSpeaker]), isTrue);
    expect(onlyPhoneSpeakers([AVAudioSessionPort.builtInReceiver]), isTrue);
    expect(onlyPhoneSpeakers([]), isTrue);
  });

  test('switching the same headphones to another profile is not a loss', () {
    // 按住說話時 AirPods 會從 A2DP 切成通話用的 HFP
    for (final type in [
      AVAudioSessionPort.bluetoothHfp,
      AVAudioSessionPort.bluetoothA2dp,
      AVAudioSessionPort.carAudio,
    ]) {
      expect(onlyPhoneSpeakers([type]), isFalse, reason: type.name);
    }
  });

  test('repeated begin and end are announced once', () {
    final interruptions = AudioInterruptions();
    final changes = <bool>[];
    interruptions.changes.listen(changes.add);
    interruptions
      ..end()
      ..begin()
      ..begin()
      ..end()
      ..end();

    expect(changes, [true, false]);
  });
}
