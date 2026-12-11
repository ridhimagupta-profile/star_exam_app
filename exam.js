(() => {
 const data=window.EXAM_DATA, questions=data.questions, responses=data.responses, csrf=document.querySelector('meta[name="csrf-token"]').content;
 let current=0, saving=Promise.resolve();
 const $=id=>document.getElementById(id);
 const answered=id=>responses[String(id)]?.answer!==null && responses[String(id)]?.answer!==undefined;
 const reviewed=id=>!!responses[String(id)]?.review;
 async function post(url,body){
  const r=await fetch(url,{method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":csrf},credentials:"same-origin",body:JSON.stringify(body)});
  if(r.status===410){location.reload();return null;} if(!r.ok)throw Error("Request failed"); return r.json();
 }
 function saveAnswer(qid,value){
  $("save-state").textContent="Saving…";
  saving=saving.then(()=>post("/api/response",{question_id:qid,answer:value}));
  saving.then(()=>{$("save-state").textContent="All changes saved";}).catch(()=>{$("save-state").textContent="Save failed. Check connection.";});
 }
 function render(){
  const q=questions[current];$("question-number").textContent=`QUESTION ${current+1} OF ${questions.length}`;
  $("question-text").textContent=q.text;$("progress").style.width=`${(current+1)/questions.length*100}%`;
  $("options").replaceChildren();
  q.options.forEach((value,i)=>{
   const label=document.createElement("label");label.className="option"+(responses[String(q.id)]?.answer===i?" selected":"");
   const radio=document.createElement("input");radio.type="radio";radio.name="answer";radio.checked=responses[String(q.id)]?.answer===i;
   radio.addEventListener("change",()=>{responses[String(q.id)].answer=i;render();saveAnswer(q.id,i);});
   const span=document.createElement("span");span.textContent=value;label.append(radio,span);$("options").append(label);
  });
  $("previous").disabled=current===0;$("previous").style.opacity=current===0?".45":"1";
  $("next").textContent=current===questions.length-1?"Last question":"Next";
  $("mark-review").textContent=reviewed(q.id)?"Remove review mark":"Mark for review";
  $("question-grid").replaceChildren();
  questions.forEach((item,index)=>{const b=document.createElement("button");b.type="button";b.className="q-number";b.textContent=item.id;
   if(answered(item.id))b.classList.add("answered");if(reviewed(item.id))b.classList.add("review");if(index===current)b.classList.add("current");
   b.addEventListener("click",()=>{current=index;render();});$("question-grid").append(b);});
  const count=questions.filter(x=>answered(x.id)).length;
  $("answered-count").textContent=count;$("unanswered-count").textContent=questions.length-count;
  $("review-count").textContent=questions.filter(x=>reviewed(x.id)).length;
 }
 $("previous").onclick=()=>{if(current>0){current--;render();}};
 $("next").onclick=()=>{if(current<questions.length-1){current++;render();}};
 $("mark-review").onclick=async()=>{try{const result=await post("/api/review",{question_id:questions[current].id});if(result){responses[String(questions[current].id)].review=result.marked;render();}}catch(e){$("save-state").textContent="Could not save review mark.";}};
 function confirmSubmit(){const count=questions.filter(x=>answered(x.id)).length;$("submit-summary").textContent=`${count} answered, ${70-count} unanswered, ${questions.filter(x=>reviewed(x.id)).length} marked for review.`;$("confirm-modal").hidden=false;}
 $("submit").onclick=confirmSubmit;$("cancel-submit").onclick=()=>$("confirm-modal").hidden=true;
 $("submit-form").addEventListener("submit",async e=>{e.preventDefault();try{await saving;e.target.submit();}catch(_){$("save-state").textContent="Could not confirm all saved answers. Please retry."; }});
 function tick(){const remaining=Math.max(0,data.deadline-Math.floor(Date.now()/1000));const h=Math.floor(remaining/3600),m=Math.floor(remaining%3600/60),s=remaining%60;
  $("timer").textContent=[h,m,s].map(x=>String(x).padStart(2,"0")).join(":");if(remaining===0){$("submit-form").requestSubmit();}}
 render();tick();setInterval(tick,1000);
})();
