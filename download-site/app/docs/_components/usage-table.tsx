import { Check, ChevronRight, FileText, Minus } from "lucide-react";
import { usageModes } from "../_lib/usage";

function Requirement({ required }: { required: boolean }) {
  return (
    <td className="px-1 py-3 text-center">
      {required ? (
        <Check aria-hidden="true" className="mx-auto size-4 text-[#7CFFB2]" />
      ) : (
        <Minus aria-hidden="true" className="mx-auto size-4 text-[#8497B2]" />
      )}
      <span className="sr-only">{required ? "需要" : "无需"}</span>
    </td>
  );
}

export function UsageTable() {
  return (
    <section id="modes" aria-labelledby="modes-title" className="mb-6 scroll-mt-6">
      <div className="mb-2 flex items-center justify-between gap-2">
        <h2 id="modes-title" className="text-lg font-semibold text-white">使用方式</h2>
        <a href="/index.md" type="text/markdown" className="inline-flex min-h-10 items-center gap-1.5 text-sm text-[#9DBDE4] hover:text-white hover:underline">
          <FileText size={15} aria-hidden="true" />产品说明 · Markdown
        </a>
      </div>
      <table className="w-full text-left text-sm text-[#B5C4DE]" aria-labelledby="modes-title">
        <thead className="border-b border-white/15 text-xs">
          <tr>
            <th scope="col" className="pb-2 font-medium">用途</th>
            <th scope="col" className="w-14 pb-2 text-center font-medium sm:w-24">框选窗口</th>
            <th scope="col" className="w-16 pb-2 text-center font-medium sm:w-28">连接服务端</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-white/10 border-b border-white/10">
          {usageModes.map(({ name, capture, connect, result, href }) => (
            <tr key={name}>
              <th scope="row" className="py-3 pr-2 font-normal">
                <a href={href} className="inline-flex items-center gap-1 font-semibold text-[#82BCFF] hover:underline">
                  {name}<ChevronRight aria-hidden="true" size={14} />
                </a>
                <span className="mt-1 block leading-5 md:ml-4 md:mt-0 md:inline">{result}</span>
              </th>
              <Requirement required={capture} />
              <Requirement required={connect} />
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
