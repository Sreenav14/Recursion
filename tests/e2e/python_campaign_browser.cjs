// The write allowlist is limited to the one synthetic approval.
const assert=require("node:assert/strict");
const {readFileSync}=require("node:fs");
const {chromium}=require("playwright");
const fixture=JSON.parse(readFileSync(".local/restricted-acceptance-072/fixture.json","utf8"));
assert.equal(process.env.RECURSION_ACCEPTANCE_DISPOSABLE,"1");
const token=process.env.RECURSION_ACCEPTANCE_TOKEN;
assert.equal(fixture.objective,"Synthetic Python campaign acceptance: compare inventory decisions in multi-file Python");
assert.match(token,/^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/);
const ui="http://127.0.0.1:5275", api="http://127.0.0.1:28000";
const p="/api/v1/workspaces/"+fixture.workspace_id+"/projects/"+fixture.project_id+"/research/intakes/"+fixture.plan_id;
const path="/w/"+fixture.workspace_id+"/p/"+fixture.project_id+"/research/"+fixture.plan_id;
async function read(suffix){const r=await fetch(api+p+suffix,{headers:{Authorization:"Bearer "+token}});assert.equal(r.status,200);return r.json()}
(async()=>{
  assert.equal((await read("")).objective,fixture.objective);
  assert.equal(await read("/run"),null);
  const browser=await chromium.launch({executablePath:"C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
          headless:true,chromiumSandbox:true,args:["--disable-gpu","--renderer-process-limit=1"]});
  try{
    const page=await browser.newPage();
    let armed=false,writes=0;
    await page.route("**/*",route=>{
      const req=route.request(), url=new URL(req.url());
      if(url.origin!==ui)return route.abort();
      if(["GET","HEAD"].includes(req.method()))return route.continue();
      if(armed&&writes===0&&req.method()==="POST"&&url.pathname===p+"/approve"){
        const body=req.postDataJSON();
        if(body.plan_sha256===fixture.plan_sha256&&body.automatic_restricted_execution===true&&body.model_execution==="local_development"){
          writes++;return route.continue();
        }
      }
      return route.abort();
    });
    await page.goto(ui+path,{waitUntil:"domcontentloaded"});
    const login=page.getByRole("textbox",{name:"Development bearer token"});
    await login.fill(token);
    await page.getByRole("button",{name:"Sign in",exact:true}).click();
    await page.getByRole("checkbox",{name:/Send the objective/}).check({timeout:25000});
    await page.getByRole("checkbox",{name:"Automatically queue restricted experiments"}).check();
    const response=page.waitForResponse(r=>r.url()===ui+p+"/approve"&&r.request().method()==="POST");
    armed=true;
    await page.getByRole("button",{name:"Approve and start model research"}).click();
    const approval=await response;
    assert.equal(approval.status(),202,await approval.text());
    assert.equal(writes,1);
    console.log(JSON.stringify({accepted:true,writes,plan:fixture.plan_id}));
    // Release Edge while the microVM memory gate runs; final results are checked separately.
  }finally{await browser.close()}
})().catch(err=>{console.error(err);process.exitCode=1});
