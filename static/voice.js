'use strict';

// Unlock playback during a local button gesture. Speech text stays on this PC.
class OfficeVoice {
  constructor(token, showError) {
    this.token=token;
    this.showError=showError;
    this.sequence=0;
  }
  unlock() {
    const AudioEngine=window.AudioContext||window.webkitAudioContext;
    if(!AudioEngine)return;
    try {
      this.context??=new AudioEngine();
      if(this.context.state!=='running')this.context.resume().catch(()=>{});
    } catch { /* speak() also supports a local Korean browser voice. */ }
  }
  stop() {
    this.sequence+=1;
    this.request?.abort();
    if(this.source) {
      this.source.onended=null;
      try { this.source.stop(); } catch {}
      this.source.disconnect();
      this.source=null;
    }
    if(this.utterance) {
      window.speechSynthesis?.cancel();
      this.utterance=null;
    }
  }
  async speak(phrase, after) {
    this.stop();
    const sequence=this.sequence;
    const finished=()=>{if(sequence===this.sequence)after?.();};
    const request=new AbortController();
    this.request=request;
    try {
      if(!this.context||this.context.state!=='running')throw Error('Audio context is suspended');
      const response=await fetch('/api/voice-preview',{
        method:'POST',headers:{'Content-Type':'application/json','X-AX-Token':this.token},
        body:JSON.stringify({text:phrase}),signal:request.signal
      });
      if(!response.ok)throw Error('Korean voice service unavailable');
      const audio=await this.context.decodeAudioData(await response.arrayBuffer());
      if(sequence!==this.sequence)return;
      const source=this.context.createBufferSource();
      this.source=source;
      source.buffer=audio;
      source.connect(this.context.destination);
      source.onended=()=>{source.disconnect();this.source=null;finished();};
      source.start();
    } catch {
      if(sequence!==this.sequence)return;
      const voice=window.speechSynthesis?.getVoices().find(v=>v.localService&&/^ko(?:[-_]|$)/i.test(v.lang));
      if(!voice) {
        this.showError('한국어 음성을 재생하지 못했습니다. 한국어 음성 듣기를 눌러 다시 시도하세요.');
        return;
      }
      const utterance=new SpeechSynthesisUtterance(phrase);
      this.utterance=utterance;
      utterance.voice=voice;
      utterance.lang='ko-KR';
      utterance.onend=finished;
      utterance.onerror=()=>{if(sequence===this.sequence)this.showError('한국어 음성을 재생하지 못했습니다.');};
      window.speechSynthesis.speak(utterance);
    } finally {
      if(this.request===request)this.request=null;
    }
  }
}
