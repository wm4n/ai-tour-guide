import 'dart:async';

import 'package:just_audio_platform_interface/just_audio_platform_interface.dart';
import 'package:plugin_platform_interface/plugin_platform_interface.dart';

/// 讓播放器跑到沒有事可做（正在播或已收尾）。
Future<void> settleAudio() async {
  for (var i = 0; i < 20; i++) {
    await Future<void>.delayed(Duration.zero);
  }
}

/// 換掉 just_audio 的原生端，跑真的 `AudioPlayer`。
class FakeJustAudio extends JustAudioPlatform with MockPlatformInterfaceMixin {
  FakeNativePlayer? current;
  Duration duration = const Duration(seconds: 2);
  int plays = 0;

  /// 每次跳到哪裡。
  final seeks = <Duration?>[];
  Completer<void>? loadGate; // 讓測試卡住載入
  Completer<void>? seekGate; // 讓測試卡住跳位置

  @override
  Future<AudioPlayerPlatform> init(InitRequest request) async =>
      current = FakeNativePlayer(request.id, this);

  @override
  Future<DisposePlayerResponse> disposePlayer(
    DisposePlayerRequest request,
  ) async {
    current?.stopPlaying();
    return DisposePlayerResponse();
  }

  @override
  Future<DisposeAllPlayersResponse> disposeAllPlayers(
    DisposeAllPlayersRequest request,
  ) async => DisposeAllPlayersResponse();
}

/// 原生播放器：載入就緒；play 一直到 [finish]（念完）或被停下才返回。
class FakeNativePlayer extends AudioPlayerPlatform {
  FakeNativePlayer(super.id, this._platform);

  final FakeJustAudio _platform;

  final _events = StreamController<PlaybackEventMessage>.broadcast();
  var _state = ProcessingStateMessage.idle;
  Completer<void>? _playing;

  bool get playing => _playing != null;

  void finish() {
    _broadcast(ProcessingStateMessage.completed);
    stopPlaying();
  }

  void stopPlaying() {
    _playing?.complete();
    _playing = null;
  }

  void _broadcast(ProcessingStateMessage state) {
    _state = state;
    _events.add(
      PlaybackEventMessage(
        processingState: state,
        updateTime: DateTime.now(),
        updatePosition: Duration.zero,
        bufferedPosition: Duration.zero,
        duration: _platform.duration,
        icyMetadata: null,
        currentIndex: 0,
        androidAudioSessionId: null,
      ),
    );
  }

  @override
  Stream<PlaybackEventMessage> get playbackEventMessageStream => _events.stream;

  @override
  Future<LoadResponse> load(LoadRequest request) async {
    await _platform.loadGate?.future;
    _broadcast(ProcessingStateMessage.ready);
    return LoadResponse(duration: _platform.duration);
  }

  @override
  Future<PlayResponse> play(PlayRequest request) async {
    if (_playing == null && _state != ProcessingStateMessage.completed) {
      _platform.plays++;
      _playing = Completer<void>();
      await _playing!.future;
    }
    return PlayResponse();
  }

  @override
  Future<PauseResponse> pause(PauseRequest request) async {
    stopPlaying();
    return PauseResponse();
  }

  @override
  Future<SeekResponse> seek(SeekRequest request) async {
    _platform.seeks.add(request.position);
    await _platform.seekGate?.future;
    return SeekResponse();
  }

  @override
  Future<SetVolumeResponse> setVolume(SetVolumeRequest request) async =>
      SetVolumeResponse();

  @override
  Future<SetSpeedResponse> setSpeed(SetSpeedRequest request) async =>
      SetSpeedResponse();

  @override
  Future<SetPitchResponse> setPitch(SetPitchRequest request) async =>
      SetPitchResponse();

  @override
  Future<SetSkipSilenceResponse> setSkipSilence(
    SetSkipSilenceRequest request,
  ) async => SetSkipSilenceResponse();

  @override
  Future<SetLoopModeResponse> setLoopMode(SetLoopModeRequest request) async =>
      SetLoopModeResponse();

  @override
  Future<SetShuffleModeResponse> setShuffleMode(
    SetShuffleModeRequest request,
  ) async => SetShuffleModeResponse();

  @override
  Future<SetShuffleOrderResponse> setShuffleOrder(
    SetShuffleOrderRequest request,
  ) async => SetShuffleOrderResponse();

  @override
  Future<SetAutomaticallyWaitsToMinimizeStallingResponse>
  setAutomaticallyWaitsToMinimizeStalling(
    SetAutomaticallyWaitsToMinimizeStallingRequest request,
  ) async => SetAutomaticallyWaitsToMinimizeStallingResponse();

  @override
  Future<SetCanUseNetworkResourcesForLiveStreamingWhilePausedResponse>
  setCanUseNetworkResourcesForLiveStreamingWhilePaused(
    SetCanUseNetworkResourcesForLiveStreamingWhilePausedRequest request,
  ) async => SetCanUseNetworkResourcesForLiveStreamingWhilePausedResponse();

  @override
  Future<SetPreferredPeakBitRateResponse> setPreferredPeakBitRate(
    SetPreferredPeakBitRateRequest request,
  ) async => SetPreferredPeakBitRateResponse();

  @override
  Future<SetAndroidAudioAttributesResponse> setAndroidAudioAttributes(
    SetAndroidAudioAttributesRequest request,
  ) async => SetAndroidAudioAttributesResponse();

  @override
  Future<DisposeResponse> dispose(DisposeRequest request) async {
    stopPlaying();
    return DisposeResponse();
  }
}
