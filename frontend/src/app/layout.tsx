import type { Metadata } from "next";
import { Providers } from "@/components/providers";
import "./globals.css";

export const metadata: Metadata = {
  title: "Arctic Policy Intelligence Engine",
  description: "JAG Decision Support — Arctic Legal Intelligence System",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" suppressHydrationWarning>
      <body className="antialiased">
        <div className="arctic-bg-layer" aria-hidden="true" />
        <div className="relative z-10">
          <Providers>{children}</Providers>
        </div>
        <script
          dangerouslySetInnerHTML={{
            __html: `
(function(){
  function killToolbar(){
    var els=document.body.children;
    for(var i=els.length-1;i>=0;i--){
      var el=els[i];
      if(el.className&&el.className.toString&&el.className.toString().indexOf('arctic-bg-layer')!==-1)continue;
      if(el.className&&el.className.toString&&el.className.toString().indexOf('relative')!==-1)continue;
      if(el.tagName==='SCRIPT')continue;
      if(el.tagName==='NEXT-ROUTE-ANNOUNCER')continue;
      var s=window.getComputedStyle(el);
      if(s.position==='fixed'&&(s.bottom==='0px'||s.bottom==='0')){
        el.remove();
      }
    }
    var all=document.querySelectorAll('iframe[style*="bottom"],div[style*="bottom: 0"][style*="fixed"],div[style*="bottom:0"][style*="fixed"]');
    all.forEach(function(n){n.remove();});
  }
  killToolbar();
  var mo=new MutationObserver(function(){killToolbar();});
  mo.observe(document.body,{childList:true,subtree:false});
  setInterval(killToolbar,2000);
})();
`,
          }}
        />
      </body>
    </html>
  );
}
