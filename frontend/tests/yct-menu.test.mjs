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
const catalog = JSON.parse(readFileSync(new URL("demoMenu.json",dir),"utf8"));
const result = buildSync({stdin:{contents:readFileSync(new URL("YctSidebar.tsx",dir),"utf8")+"\nexport { groups };",resolveDir:require("node:url").fileURLToPath(dir),loader:"tsx"},write:false,bundle:true,platform:"node",packages:"external",format:"cjs",jsx:"automatic",loader:{".css":"empty"}});
const mod={exports:{}};
new Function("module","require",result.outputFiles[0].text)(mod,require);
import {sidebarTarget} from "../src/modules/yct/yctRoute.ts";
const {groups,YctSidebar,isYctShortcut}=mod.exports;
const sections = groups.flatMap(g=>g.sections);
const items = sections.flatMap(s=>s.items);
console.log("links",items.length,"pending",sections.flatMap(s=>s.pending).length);
test("演示账套全部分组映射到已有入口或标明未配置",()=>{
  assert.equal(Object.keys(catalog).length,12);
  assert.equal(sections.filter(s=>s.title).length,30);
  const names = Object.values(catalog).flatMap(g=>Object.values(g).flat());
  const doc = readFileSync(new URL("../../docs/business-rules/lemon-erp-demo-navigation.md",import.meta.url),"utf8");
  assert.deepEqual(names,[...doc.matchAll(/^- (.+)$/gm)].map(m=>m[1]));
  assert.equal(names.length,178);
  for(const [name,parts] of Object.entries(catalog)) for(const [title,labels] of Object.entries(parts)){
    const section=groups.find(g=>g.name===name).sections.find(s=>s.title===title);
    for(const label of labels) assert.ok(section.pending.includes(label)||section.items.some(l=>l.label===label||l.aliases?.includes(label)),label);
  }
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
    assert.ok(html.includes('aria-current="page">'+item.label),item.label);
  }
});
