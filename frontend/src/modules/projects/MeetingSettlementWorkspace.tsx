import { Tabs } from "antd";
import { useState } from "react";
import type { UserProfile } from "../../shared/api/l1";
import { CooperationOverview } from "./CooperationOverview";
import { ExhibitionWorkspace } from "./ExhibitionWorkspace";

type SettlementTab="settlement"|"funding";

export function MeetingSettlementWorkspace({currentUser,initialTab="settlement"}:{
  currentUser:UserProfile;
  initialTab?:SettlementTab;
}){
  const [activeTab,setActiveTab]=useState<SettlementTab>(initialTab);
  return <section className="conference-settlement-workspace">
    <h2>项目结算</h2>
    <Tabs
      activeKey={activeTab}
      onChange={key=>setActiveTab(key as SettlementTab)}
      items={[
        {
          key:"settlement",
          label:"项目结算",
          children:<ExhibitionWorkspace key="meeting-project-settlement" currentUser={currentUser} mode="settlement" hideTitle/>,
        },
        {
          key:"funding",
          label:"合作资金总览",
          children:<CooperationOverview/>,
        },
      ]}
    />
  </section>;
}
