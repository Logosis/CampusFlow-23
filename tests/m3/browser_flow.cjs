// Optional browser behavior test. Start tests.m3.browser_server first; requires Playwright.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const base = 'http://127.0.0.1:8913';
(async()=>{
  const browser=await chromium.launch({headless:true,channel:process.env.M3_TEST_BROWSER_CHANNEL || 'chrome'});
  const page=await browser.newPage({viewport:{width:1280,height:900}});
  const errors=[];page.on('pageerror',error=>errors.push(error.message));
  const signin=async account=>{console.log('Role:',account);await page.goto(base+'/__test__/signin/'+account);await page.locator('#identity').filter({hasText:account}).waitFor();};
  const tab=async text=>{await page.getByRole('tab',{name:text,exact:true}).click();};
  page.on('response',response=>{if(response.status()>=400)console.log('HTTP',response.status(),new URL(response.url()).pathname);});
  const notice=async text=>{await page.locator('#notice').filter({hasText:text}).waitFor();};
  const action=async (label, field, value)=>{
    await page.getByRole('button',{name:label,exact:true}).click();
    if(field)await page.getByRole('dialog').getByLabel(field).fill(value);
    await page.getByRole('dialog').getByRole('button',{name:'确认'+label,exact:true}).click();
    await page.getByRole('dialog').waitFor({state:'hidden'});
  };
  const report=async location=>{
    await tab('提交报修');await page.getByLabel('报修教室').selectOption('sp-school');
    await page.getByLabel('具体位置').fill(location);await page.getByLabel('故障描述').fill('浏览器测试：灯具无法正常使用');
    await page.getByRole('button',{name:'提交报修',exact:true}).click();
  };
  try{
    await signin('student1');await report('走廊灯具');await notice('报修已提交');
    const confirmation=await page.locator('#notice').textContent();
    assert.match(confirmation,/工单编号：[^。]+。/);
    assert.match(confirmation,/待派单/);
    assert.equal(await page.getByRole('tab',{name:'派单管理'}).count(),0);
    assert.equal(await page.getByRole('tab',{name:'派单管理'}).isVisible(),false);
    await signin('dispatcher');
    await page.getByRole('button',{name:'选择承接人'}).click();
    await page.getByLabel('承接人',{exact:true}).selectOption('u-technician');
    await page.getByRole('button',{name:'确认派单'}).click();await notice('已派单');
    await signin('technician');await tab('处理任务');await action('开始维修');await notice('维修中');
    await action('提交完工','完工说明','更换灯具，待验收');await notice('待验收');
    await signin('inspector');await action('退回返修','退回原因（选填）','亮度仍不足');await notice('维修中');
    await signin('technician');await tab('处理任务');await action('提交完工','完工说明','调整灯具亮度');await notice('待验收');
    await signin('inspector');await action('验收通过','验收说明（选填）','照明恢复');await notice('已验收');
    await signin('student1');await tab('处理任务');await action('提交评价','维修评价','维修后正常使用');await notice('已验收');
    await report('重复报修');await notice('报修已提交');await tab('工单查询');
    const duplicate=page.locator('#orders-list .card').filter({has:page.getByRole('heading',{name:'重复报修',exact:true})});
    await duplicate.getByRole('button',{name:'取消工单'}).click();
    await page.getByLabel('取消原因（选填）').fill('重复提交');await page.getByRole('button',{name:'确认取消工单'}).click();await notice('已取消');
    const retried=[];
    page.on('request', req=>{
      if(req.url().endsWith('/m3/report_fault'))retried.push(req.postDataJSON().requestId);
    });
    await page.request.post(base+'/__test__/lose-next-report');
    await report('回执丢失测试');await notice('服务暂时无法确认结果');
    await page.reload();await page.getByRole('button',{name:'核实并重试原请求'}).waitFor();
    const retry=page.getByRole('button',{name:'核实并重试原请求'});
    const failOnce=(name,status,code)=>page.route('**/m3/'+name,route=>route.fulfill({
      status,json:{ok:false,data:null,error:{code,message:'测试故障'}}
    }),{times:1});
    await failOnce('report_fault',401,'UNAUTHENTICATED');
    await retry.click();await notice('登录已失效');
    assert.ok(await retry.isVisible());
    await signin('student1');
    await page.locator('#report-space option[value="sp-school"]').waitFor({state:'attached'});
    await failOnce('report_fault',403,'FORBIDDEN');
    await retry.click();await notice('当前账号没有');
    assert.ok(await retry.isVisible());
    await failOnce('get_report_locations',503,'UNAVAILABLE');
    await retry.click();await notice('刷新失败');
    assert.equal(retried.length,4);assert.equal(new Set(retried).size,1);
    assert.match(await page.locator('#notice').innerText(),/待派单/);
    assert.doesNotMatch(await page.locator('#notice').innerText(),/保留原请求重试/);
    await page.locator('#pending').waitFor({state:'hidden'});
    const replayNotice=await page.locator('#notice').textContent();
    await tab('工单查询');await page.locator('#orders-list .card').nth(2).waitFor();assert.equal(await page.locator('#orders-list .card').count(),3);
    const lostCard=page.locator('#orders-list .card').filter({hasText:'回执丢失测试'});
    assert.equal(await lostCard.count(),1);
    const orderId=(await lostCard.innerText()).match(/工单 (\S+) ·/)[1];
    assert.ok(replayNotice.includes(orderId), '重试成功后应显示同一工单编号');
    const completed=page.locator('#orders-list .card').filter({hasText:'走廊灯具'});
    await completed.getByRole('button',{name:'查看进度'}).click();
    const progress=page.getByRole('dialog');
    await progress.getByText(/上报人已评价/).waitFor();
    assert.match(await progress.innerText(),/维修后正常使用/);
    assert.doesNotMatch(await progress.innerText(),/亮度仍不足|调整灯具亮度/);
    await progress.getByRole('button',{name:'关闭'}).click();
    // Advance the isolated clock. Only the outstanding order should escalate.
    assert.ok((await page.request.post(base+'/__test__/next-day')).ok());
    await lostCard.getByRole('button',{name:'查看进度'}).click();
    await progress.getByText(/故障已上报/).waitFor();
    assert.doesNotMatch(await progress.innerText(),/u-supervisor|升级收件人/);
    await progress.getByRole('button',{name:'关闭'}).click();
    await signin('admin');await tab('维修统计');
    await page.getByLabel('开始日期',{exact:true}).filter({visible:true}).fill('2026-10-14');
    await page.getByLabel('结束日期（不含）',{exact:true}).filter({visible:true}).fill('2026-10-17');
    await page.getByRole('button',{name:'查看统计'}).click();
    await page.locator('#stats-result .stat strong').first().filter({hasText:'3'}).waitFor();
    assert.equal(await page.locator('#stats-result').getByText('已验收：1',{exact:true}).count(),1);
    assert.equal(await page.locator('#stats-result').getByText('已取消：1',{exact:true}).count(),1);
    const dir=path.resolve('tmp/m3-browser');fs.mkdirSync(dir,{recursive:true});
    await page.screenshot({path:path.join(dir,'statistics.png'),fullPage:true});
    await tab('工单查询');await page.locator('#view').selectOption('MANAGED');await page.getByRole('button',{name:'查询',exact:true}).click();
    await lostCard.getByRole('button',{name:'查看进度'}).click();
    await progress.getByText(/超时/).first().waitFor();
    assert.match(await progress.innerText(),/升级收件人.*u-supervisor/);
    await progress.getByRole('button',{name:'关闭'}).click();
    await completed.getByRole('button',{name:'查看进度'}).click();
    await page.getByRole('dialog').getByText('验收退回返修',{exact:false}).waitFor();
    assert.match(await progress.innerText(),/亮度仍不足/);
    await page.screenshot({path:path.join(dir,'progress.png')});
    await page.setViewportSize({width:390,height:844});
    await progress.evaluate(node=>node.scrollTop=0);
    await progress.screenshot({path:path.join(dir,'mobile.png')});
    const last=progress.locator('.timeline li').last();
    assert.match(await last.innerText(),/维修后正常使用/);
    await last.scrollIntoViewIfNeeded();
    assert.ok(await last.evaluate(node=>{
      const rect=node.getBoundingClientRect(), bounds=node.closest('dialog').getBoundingClientRect();
      return rect.top>=bounds.top && rect.bottom<=bounds.bottom && rect.bottom<=innerHeight;
    }));
    await progress.screenshot({path:path.join(dir,'mobile-bottom.png')});
    assert.equal(await progress.evaluate(node=>node.scrollWidth>node.clientWidth),false);
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
    // A successful refresh may also return no eligible rooms. Keep the receipt.
    await signin('student2');
    await page.request.post(base+'/__test__/lose-next-report');
    await report('刷新后教室列表为空');await notice('服务暂时无法确认结果');
    await page.route('**/m3/get_report_locations',route=>route.fulfill({
      status:200,json:{ok:true,data:{items:[],nextCursor:null},error:null}
    }),{times:1});
    await retry.click();await notice('没有可报修的教室');
    const emptyNotice=await page.locator('#notice').innerText();
    assert.match(emptyNotice,/工单编号：[^。]+。.*待派单/);
    await tab('工单查询');
    const only=page.locator('#orders-list .card').filter({hasText:'刷新后教室列表为空'});
    await only.waitFor();
    assert.ok(emptyNotice.includes((await only.innerText()).match(/工单 (\S+) ·/)[1]));
    assert.equal(await page.locator('#orders-list .card').count(),1);
    assert.deepEqual(errors,[]);
    console.log('Browser flow passed: report, dispatch, repair, return, acceptance, evaluation, cancellation, lost-response replay, statistics, desktop/mobile layout. D/M1 simulated.');
  }catch(error){
    const dir=path.resolve('tmp/m3-browser');fs.mkdirSync(dir,{recursive:true});
    await page.screenshot({path:path.join(dir,'failure.png'),fullPage:true});
    console.error('Last notice:',await page.locator('#notice').textContent());
    console.error('Page errors:',errors);
    throw error;
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exit(1);});
