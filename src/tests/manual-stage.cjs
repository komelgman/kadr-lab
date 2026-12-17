// Stage-specific fixtures still exercise the processing API outside the watch UI.
module.exports=(page,stage)=>page.evaluate(async stage=>{
  video.pause();
  utteranceAudio.pause();
  processingBusy=true;
  try{
    const base={job:playback.id,owner:clientId};
    if(stage==="recognition"){
      processingState=await api("processing/start",{...base,from_s:segment.start,to_s:segment.end,
        recording:processingRecording(),profile:processingProfile(),...processingTools(),
        subtitles:window.KadrSubtitles?.options()||undefined});
      selectedUtterance=null;
    }else{
      processingState=await api("processing/process",{...base,stage,
        utterance_id:stage==="synthesis"?selectedUtterance:undefined});
    }
  }finally{processingBusy=false;processingRender();}
},stage);
