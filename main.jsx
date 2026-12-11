import React, {useEffect, useMemo, useState} from 'react';
import {createRoot} from 'react-dom/client';
import {Check, ChevronLeft, ChevronRight, Clock3, LogOut, Flag, FileDown} from 'lucide-react';
import './style.css';

function App(){
  const [csrf,setCsrf]=useState('');
  const [user,setUser]=useState(null);
  const [path,setPath]=useState(location.pathname);
  const [error,setError]=useState('');
  const [busy,setBusy]=useState(false);
  useEffect(()=>{fetch('/api/bootstrap').then(r=>r.json()).then(d=>{setCsrf(d.csrf_token);setUser(d.user);});},[]);
  const go=p=>{history.pushState({},'',p);setPath(p);setError('');};
  useEffect(()=>{const f=()=>setPath(location.pathname);addEventListener('popstate',f);return()=>removeEventListener('popstate',f);},[]);
  async function post(url,data={}) {
    const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},body:JSON.stringify(data)});
    const d=await r.json().catch(()=>({}));
    if(!r.ok) throw new Error(d.error || (d.expired?'Time expired.':'Request failed.'));
    return d;
  }
  async function login(e,admin=false){
    e.preventDefault();setBusy(true);setError('');
    const fd=new FormData(e.currentTarget);
    try {const d=await post(admin?'/api/admin/login':'/api/login',{email:fd.get('email'),password:fd.get('password')});setCsrf(d.csrf_token);setUser({role:admin?'admin':'student',email:fd.get('email')});go(d.redirect);}
    catch(x){setError(x.message);}finally{setBusy(false);}
  }
  async function logout(){await post('/api/logout').catch(()=>{});setUser(null);go('/login');}
  if(path==='/login'||path==='/admin/login'||!user){
    const admin=path.startsWith('/admin');
    return <Shell user={user} logout={logout}><section className="login-wrap"><div className="eyebrow">{admin?'ADMINISTRATION':'STUDENT ACCESS'}</div><h1>{admin?'Administrator sign in':'Sign in to your examination'}</h1><p className="muted">{admin?'Access examination records and exports.':'Enter the email address and password provided to you.'}</p><form className="panel login-form" onSubmit={e=>login(e,admin)}><label>Email address</label><input name="email" type="email" autoComplete="username" required/><label>Password</label><input name="password" type="password" autoComplete="current-password" required/>{error&&<p className="error">{error}</p>}<button className="button primary full" disabled={busy}>{busy?'Signing in…':'Sign in'}</button></form>{!admin&&<a className="admin-link" href="/admin/login" onClick={e=>{e.preventDefault();go('/admin/login')}}>Administrator sign in</a>}</section></Shell>;
  }
  if(path.startsWith('/admin/submissions')) return <Admin csrf={csrf} user={user} logout={logout}/>;
  if(path==='/submitted') return <Submitted post={post} user={user} logout={logout}/>;
  return <Exam csrf={csrf} post={post} user={user} logout={logout}/>;
}

function Shell({children,user,logout}){return <><header className="topbar"><a className="brand" href="/" onClick={e=>e.preventDefault()}><span className="brand-mark">E</span>Examination Portal</a>{user&&<div className="account"><span>{user.email}</span><button className="text-button" onClick={logout}><LogOut size={15}/> Log out</button></div>}</header><main className="page">{children}</main><footer className="footer">Examination Portal</footer></>}

function Exam({post,user,logout}){
 const [data,setData]=useState(null),[current,setCurrent]=useState(0),[saving,setSaving]=useState(false),[remaining,setRemaining]=useState(0),[submitting,setSubmitting]=useState(false),[error,setError]=useState('');
 useEffect(()=>{fetch('/api/exam').then(async r=>{if(r.status===409){location.href='/submitted';return null;}if(!r.ok)throw new Error('Unable to load the examination.');return r.json();}).then(d=>{if(d)setData(d)}).catch(e=>setError(e.message));},[]);
 useEffect(()=>{if(!data)return;const tick=()=>{const left=Math.max(0,data.deadline-Math.floor(Date.now()/1000));setRemaining(left);if(left===0)finish(true);};tick();const id=setInterval(tick,1000);return()=>clearInterval(id);},[data]);
 const responses=data?.responses||{};
 const answered=Object.values(responses).filter(x=>x.answer!==null).length;
 const reviews=Object.values(responses).filter(x=>x.review).length;
 const fmt=n=>`${String(Math.floor(n/3600)).padStart(2,'0')}:${String(Math.floor(n%3600/60)).padStart(2,'0')}:${String(n%60).padStart(2,'0')}`;
 async function choose(option){const q=data.questions[current];setData(d=>({...d,responses:{...d.responses,[q.id]:{...d.responses[q.id],answer:option}}}));setSaving(true);try{await post('/api/response',{question_id:q.id,answer:option});}catch(e){setError(e.message);}finally{setSaving(false);}}
 async function review(){const q=data.questions[current];try{const d=await post('/api/review',{question_id:q.id});setData(v=>({...v,responses:{...v.responses,[q.id]:{...v.responses[q.id],review:d.marked}}}));}catch(e){setError(e.message);}}
 async function finish(auto=false){if(submitting)return;if(!auto&&!confirm('Submit your examination? You cannot change answers after submission.'))return;setSubmitting(true);try{await post('/api/submit');location.href='/submitted';}catch(e){setError(e.message);setSubmitting(false);}}
 if(error&&!data)return <Shell user={user} logout={logout}><p className="error">{error}</p></Shell>;
 if(!data)return <Shell user={user} logout={logout}><p>Loading examination…</p></Shell>;
 const q=data.questions[current],state=responses[q.id]||{answer:null,review:false};
 return <Shell user={user} logout={logout}><div className="exam-heading"><div><div className="eyebrow">ONLINE EXAMINATION</div><h1>Examination in progress</h1><p className="muted">70 questions · Your answers are saved automatically.</p></div><div className="timer-box"><span className="timer-label"><Clock3 size={14}/> TIME REMAINING</span><strong className={remaining<300?'urgent':''}>{fmt(remaining)}</strong></div></div>
 {error&&<div className="notice error">{error}</div>}
 <div className="exam-layout"><section className="panel question-panel"><div className="question-meta"><span>QUESTION {current+1} OF {data.questions.length}</span><span>{saving?'Saving…':'All changes saved'}</span></div><div className="progress-track"><div className="progress-fill" style={{width:`${answered/70*100}%`}}/></div><h2>{q.text}</h2><div className="options">{q.options.map((opt,i)=><button key={i} className={`option ${state.answer===i?'selected':''}`} onClick={()=>choose(i)}><span className="option-letter">{String.fromCharCode(65+i)}</span><span>{opt}</span>{state.answer===i&&<Check size={18}/>}</button>)}</div>
 <div className="question-actions"><button className="button secondary" disabled={current===0} onClick={()=>setCurrent(v=>v-1)}><ChevronLeft size={16}/> Previous</button><button className={`button ${state.review?'review-active':'outline'}`} onClick={review}><Flag size={15}/>{state.review?'Remove review mark':'Mark for review'}</button><button className="button primary" disabled={current===69} onClick={()=>setCurrent(v=>v+1)}>Next <ChevronRight size={16}/></button></div></section>
 <aside className="panel navigator"><h3>Question overview</h3><div className="legend"><span><i className="dot answered"/>Answered</span><span><i className="dot unanswered"/>Unanswered</span><span><i className="dot review"/>Review</span></div><div className="question-grid">{data.questions.map((item,i)=>{const a=responses[item.id]||{};return <button key={item.id} className={`question-number ${a.review?'review':a.answer!==null&&a.answer!==undefined?'answered':''} ${current===i?'current':''}`} onClick={()=>setCurrent(i)}>{i+1}</button>})}</div><div className="overview-counts"><div><strong>{answered}</strong><span>Answered</span></div><div><strong>{70-answered}</strong><span>Unanswered</span></div><div><strong>{reviews}</strong><span>For review</span></div></div><button className="button submit-button full" disabled={submitting} onClick={()=>finish(false)}>{submitting?'Submitting…':'Submit examination'}</button><p className="small muted">The examination is automatically submitted when time expires.</p></aside></div></Shell>;
}

function Submitted({post,user,logout}){const [result,setResult]=useState(null);useEffect(()=>{fetch('/api/submitted').then(r=>r.json()).then(setResult)},[]);return <Shell user={user} logout={logout}><section className="completion panel"><div className="completion-mark"><Check/></div><div className="eyebrow">SUBMISSION RECEIVED</div><h1>Your examination has been submitted</h1><p className="muted">Your responses have been recorded and your result has been calculated.</p>{result?.result&&<><div className="score-display"><strong>{result.result.score} / {result.result.total_questions}</strong><span>Final score</span></div><div className="receipt"><span>Candidate</span><strong>{result.email}</strong></div><div className="receipt"><span>Submission type</span><strong>{result.result.status.replaceAll('_',' ')}</strong></div></>}</section></Shell>}

function Admin({user,logout}){const [records,setRecords]=useState([]),[error,setError]=useState('');useEffect(()=>{fetch('/api/admin/submissions').then(async r=>{if(r.status===401||r.status===403){location.href='/admin/login';return {records:[]};}return r.json()}).then(d=>setRecords(d.records||[])).catch(e=>setError(e.message));},[]);return <Shell user={user} logout={logout}><div className="admin-heading"><div><div className="eyebrow">ADMINISTRATION</div><h1>Exam submissions</h1><p className="muted">Attempts, answer status and automatically calculated scores.</p></div><a className="button secondary" href="/admin/submissions.csv"><FileDown size={16}/> Export results CSV</a></div>{error&&<p className="error">{error}</p>}<div className="panel table-panel"><div className="table-scroll"><table><thead><tr><th>Candidate</th><th>Started</th><th>Submitted</th><th>Answered</th><th>Score</th><th>Status</th><th>Responses</th></tr></thead><tbody>{records.map(r=><tr key={r.id}><td>{r.name}<br/><span className="muted">{r.email}</span></td><td>{r.started_at}</td><td>{r.submitted_at||'In progress'}</td><td>{r.answered} / 70</td><td>{r.score===null?'Pending':`${r.score} / ${r.total_questions}`}</td><td>{r.status.replaceAll('_',' ')}</td><td><a href={`/admin/submissions/${r.id}.json`}>Download JSON</a></td></tr>)}{!records.length&&<tr><td colSpan="7" className="empty">No examination attempts yet.</td></tr>}</tbody></table></div></div></Shell>}

createRoot(document.getElementById('root')).render(<App/>);
