import { useRef, useState, type ReactNode } from "react";
import { ChevronRight } from "lucide-react";
import { Descriptions, Drawer, Empty, Table } from "@/components/ui";

type MetricField<Row> = {
  title: string;
  dataIndex: keyof Row & string;
  render?: (value: unknown, row: Row) => ReactNode;
};

export function GatewayMetricTable<Row extends { key: string }>({
  name, visible, secondary, rows, label,
}: {
  name: MetricField<Row>;
  visible: MetricField<Row>[];
  secondary: MetricField<Row>[];
  rows: Row[];
  label: string;
}) {
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const region = useRef<HTMLDivElement>(null);
  const selected = rows.find((row) => row.key === selectedKey);

  return (
    <div className="esi-data-list" ref={region} tabIndex={0} role="region" aria-label={label}>
      <Table<Row> className="workspace-data-table" rowKey="key" data={rows} pagination={false}
        columns={[
          { ...name, render: (_, row) => {
            const label = String(row[name.dataIndex]);
            return (
              <button type="button" className="gateway-metric-name" title={label} aria-label={`查看 ${label} 详情`}
                aria-haspopup="dialog" onClick={(event) => { trigger.current = event.currentTarget; setSelectedKey(row.key); }}>
                <span>{label}</span><ChevronRight aria-hidden="true" size={14} />
              </button>
            );
          } },
          ...visible,
        ]}
      />
      <Drawer title={selected ? String(selected[name.dataIndex]) : name.title} open={selectedKey !== null}
        onClose={() => setSelectedKey(null)} restoreFocus={() => {
          const target = trigger.current?.isConnected ? trigger.current : region.current;
          target?.focus();
        }}>
        {selected
          ? <Descriptions column={1} data={[...visible, ...secondary].map(({ title, dataIndex }) => ({
            label: title, value: String(selected[dataIndex]),
          }))} />
          : <Empty description="当前记录已移除" />}
      </Drawer>
    </div>
  );
}
