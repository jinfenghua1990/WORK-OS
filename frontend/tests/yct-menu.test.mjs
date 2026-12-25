import test from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {createRequire} from "node:module";
import React from "react";
import {renderToStaticMarkup} from "react-dom/server";
import {MemoryRouter} from "react-router-dom";
import {buildSync} from "esbuild";
const require = createRequire(import.meta.url);
const dir = new URL("../src/modules/yct/",import.meta.url);
const result = buildSync({stdin:{contents:readFileSync(new URL("YctSidebar.tsx",dir),"utf8")+"\nexport { groups };",resolveDir:require("node:url").fileURLToPath(dir),loader:"tsx"},write:false,bundle:true,platform:"node",packages:"external",format:"cjs",jsx:"automatic",loader:{".css":"empty"}});
const mod={exports:{}};
new Function("module","require",result.outputFiles[0].text)(mod,require);
import {sidebarTarget} from "../src/modules/yct/yctRoute.ts";
const {groups,YctSidebar,isYctShortcut}=mod.exports;
const sections = groups.flatMap(g=>g.sections);
const items = sections.flatMap(s=>s.items);
test("正式菜单无重复路径，核心入口均存在",()=>{
  assert.equal(new Set(items.map(i=>i.path)).size,items.length);
  for(const label of ["智能做账","财务对账","凭证管理","账簿查询","财务报表","应收应付核销","进销存汇总表","科目期初余额"])
    assert.ok(items.some(i=>i.label===label),label);
});
test("每个已配置入口有路由，业财内页只高亮一个子菜单",()=>{
  const app=readFileSync(new URL("../src/app/App.tsx",import.meta.url),"utf8");
  for(const item of items){
    assert.ok(app.includes('case "'+item.path.split("?")[0]+'":'),item.path);
    const path=sidebarTarget(item.path);
    const u=new URL(path,"http://localhost");
    if(!item.path.startsWith("/yct/")) assert.ok(isYctShortcut(u.pathname,u.search),path);
    const html=renderToStaticMarkup(React.createElement(MemoryRouter,{initialEntries:[path]},React.createElement(YctSidebar,{go:()=>{}})));
    assert.equal(html.match(/aria-expanded="true"/g)?.length,groups.length);
    assert.equal(html.match(/aria-current="page"/g)?.length,1,item.path);
    assert.equal(html.split('aria-current="page"')[1].split("</button>")[0].replace(/<[^>]*>/g,"").slice(1), item.label, item.path);
  }
});
test("workspace tabs preserve every sidebar destination and label",()=>{
  for (const item of items) {
    const target = sidebarTarget(item.path);
    const [page,search=""] = target.split("?");
    assert.deepEqual(mod.exports.yctWorkspaceTab(page,search),{path:target,label:item.label},target);
  }
});
