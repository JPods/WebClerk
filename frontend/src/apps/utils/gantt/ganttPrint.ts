/**
 * The two pages the Gantt chart prints: the task table with its timeline, and the bars alone.
 *
 * Each is written into a window of this site's own origin, so every value that comes from a record
 * (task text, project names, a person's initials) goes through esc() (D3-01, 2026-12-25). The pages
 * hold no script: intoPrintWindow prints them.
 */
import { esc } from '@/components/print/UniversalPrint';
import { formatDt } from '@/utils/fieldFormatters';
import type { GanttTask } from './gantt.types';
import type { GanttMappedTask } from './ganttDataMapper';
import { getProjectColor, type ProjectOption } from './GanttProjectSelector';

// Helper to format date for display
const formatDateShort = (date: Date | null | undefined): string => {
  if (!date) return '—';
  return formatDt(date, 'date');
};

// Project legend for print — colored dots with project names
const renderPrintProjectLegend = (selectedIds: string[], allProjects: ProjectOption[]) => {
  const items = selectedIds.map(id => {
    const proj = allProjects.find(p => String(p.id) === String(id));
    if (!proj) return '';
    const color = getProjectColor(id, selectedIds, proj.prefs?.action?.color);
    const name = proj.name || proj.intent || `Project ${id}`;
    const isChild = proj.parent_id != null;
    const pca = '-webkit-print-color-adjust:exact;print-color-adjust:exact;color-adjust:exact';
    return `<span style="display:inline-flex;align-items:center;gap:3px;margin-right:12px;${isChild ? 'margin-left:12px;' : ''}">
      <span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:${color};${pca};"></span>
      <span style="font-size:0.75em;color:${isChild ? '#6b7280' : '#374151'};font-weight:${isChild ? '400' : '600'};">${esc(name)}</span>
    </span>`;
  }).filter(Boolean).join('');
  return `<div style="display:flex;flex-wrap:wrap;gap:2px 0;margin-top:6px;">${items}</div>`;
};

// Today line for print — returns HTML string for a red vertical line at today's position
const renderPrintTodayLine = (minDate: Date, totalDays: number) => {
  const now = new Date();
  const todayOffset = (now.getTime() - minDate.getTime()) / (1000 * 60 * 60 * 24);
  const todayLeft = (todayOffset / totalDays) * 100;
  if (todayLeft < 0 || todayLeft > 100) return '';
  const pca = '-webkit-print-color-adjust:exact;print-color-adjust:exact;color-adjust:exact';
  return `<div style="position:absolute;left:${todayLeft}%;top:0;bottom:0;width:2px;background:rgb(239,68,68);z-index:5;${pca};"></div>
    <div style="position:absolute;left:${todayLeft}%;top:-14px;transform:translateX(-50%);font-size:0.58em;color:rgb(239,68,68);font-weight:600;white-space:nowrap;">Today</div>`;
};

// Shared print bar renderer — matches on-screen GanttTaskTemplate encoding
const printBarColors = {
  priority: { low: '#e2e8f0', medium: '#93c5fd', high: '#f97316', critical: '#ef4444' } as Record<string, string>,
  status: { open: '#94a3b8', 'in-progress': '#3b82f6', active: '#3b82f6', complete: '#22c55e', done: '#22c55e', 'on-hold': '#9ca3af', onhold: '#9ca3af', blocked: '#ef4444', cancelled: '#6b7280', canceled: '#6b7280', draft: '#d1d5db' } as Record<string, string>,
  priorityLabel: { low: 'L', medium: 'M', high: 'H', critical: '!' } as Record<string, string>,
};

const renderPrintBar = (task: GanttMappedTask, barLeft: number, barWidth: number, height: number) => {
  const priority = task.priority || 'medium';
  const status = (task.columnId || 'open').toLowerCase().replace(/\s+/g, '_');
  const progress = typeof task.progress === 'number' ? Math.round(task.progress * 100) : (task.percentComplete || 0);
  const priorityColor = printBarColors.priority[priority] || printBarColors.priority.medium;
  const statusColor = printBarColors.status[status] || printBarColors.status.open;
  const pLabel = printBarColors.priorityLabel[priority] || 'M';
  const assignee = task.assignedTo?.[0];
  const initials = assignee?.name ? (assignee.name.trim().split(/\s+/).length > 1
    ? assignee.name.trim().split(/\s+/).map((w: string) => w[0]).join('').toUpperCase().slice(0, 2)
    : assignee.name.slice(0, 2).toUpperCase()) : '';
  const pca = '-webkit-print-color-adjust:exact;print-color-adjust:exact;color-adjust:exact';

  // Slippage from baseline
  const slippageDays = (() => {
    if (!task.dtStartOriginal || !(task.dtStartOriginal instanceof Date)) return 0;
    if (!task.start || !(task.start instanceof Date)) return 0;
    return Math.round((task.start.getTime() - task.dtStartOriginal.getTime()) / 86400000);
  })();
  const slippageHtml = slippageDays !== 0
    ? `<span style="display:inline-flex;align-items:center;justify-content:center;min-width:14px;height:14px;padding:0 2px;border-radius:2px;font-size:0.5em;font-weight:600;background:${slippageDays > 0 ? '#fef2f2' : '#f0fdf4'};color:${slippageDays > 0 ? '#dc2626' : '#16a34a'};flex-shrink:0;${pca};">${slippageDays > 0 ? '+' : ''}${slippageDays}d</span>`
    : '';

  // Milestone: diamond marker
  const isMilestone = task.start instanceof Date && task.end instanceof Date &&
    (task.end.getTime() - task.start.getTime()) <= 86400000;
  if (isMilestone) {
    return `<div style="position:absolute;left:${barLeft}%;top:50%;transform:translateY(-50%);display:flex;align-items:center;gap:4px;overflow:visible;">
      <div style="width:12px;height:12px;background:${priorityColor};transform:rotate(45deg);flex-shrink:0;border:${task.isCritical ? '2px solid #dc2626' : '1px solid rgba(0,0,0,0.2)'};${pca};"></div>
      <span style="white-space:nowrap;font-size:0.67em;color:#111827;">${esc(task.text || '—')}</span>
      ${initials ? `<span style="display:inline-flex;align-items:center;justify-content:center;min-width:16px;height:14px;padding:0 3px;border-radius:2px;font-size:0.58em;font-weight:600;background:#dbeafe;color:#1d4ed8;flex-shrink:0;${pca};">${esc(initials)}</span>` : ''}
    </div>`;
  }

  return `<div style="position:absolute;left:${barLeft}%;width:${barWidth}%;height:${height}px;border-radius:3px;overflow:visible;min-width:6px;background:#f1f5f9;${pca};">
    <!-- Top stripe: priority -->
    <div style="position:absolute;top:0;left:0;right:0;height:3px;background:${priorityColor};border-radius:3px 3px 0 0;${pca};"></div>
    <!-- Left stripe: status -->
    <div style="position:absolute;top:0;left:0;bottom:0;width:4px;background:${statusColor};border-radius:3px 0 0 3px;${pca};"></div>
    <!-- Bottom bar: % complete -->
    <div style="position:absolute;bottom:0;left:0;right:0;height:3px;background:rgba(0,0,0,0.12);${pca};">
      <div style="height:100%;width:${Math.min(100, progress)}%;background:${progress >= 100 ? '#22c55e' : '#3b82f6'};border-radius:0 0 0 3px;${pca};"></div>
    </div>
    <!-- Content -->
    <div style="display:flex;align-items:center;gap:3px;padding:3px 6px 3px 8px;height:100%;overflow:visible;">
      ${task.isCritical ? `<span style="display:inline-flex;align-items:center;justify-content:center;min-width:14px;height:14px;padding:0 2px;border-radius:2px;font-size:0.58em;font-weight:700;background:#dc2626;color:#fff;${pca};">CP</span>` : ''}
      <span style="display:inline-flex;align-items:center;justify-content:center;min-width:14px;height:14px;padding:0 2px;border-radius:2px;font-size:0.58em;font-weight:700;background:${priorityColor};color:#fff;text-shadow:0 1px 1px rgba(0,0,0,0.3);${pca};">${pLabel}</span>
      <span style="white-space:nowrap;font-size:0.67em;color:#111827;overflow:visible;">${esc(task.text || '—')}</span>
      ${progress > 0 && progress < 100 ? `<span style="font-size:0.58em;color:#374151;flex-shrink:0;">${progress}%</span>` : ''}
      ${slippageHtml}
      ${initials ? `<span style="display:inline-flex;align-items:center;justify-content:center;min-width:16px;height:14px;padding:0 3px;border-radius:2px;font-size:0.58em;font-weight:600;background:#dbeafe;color:#1d4ed8;flex-shrink:0;${pca};">${esc(initials)}</span>` : ''}
    </div>
  </div>`;
};

/** The task list with a timeline cell on each row. */
export function ganttTablePage(tasks: GanttTask[], projects: ProjectOption[], selectedIds: string[]): string {
  // Build project names header — top-level projects only
  const topLevelIds = selectedIds.filter(id => {
    const proj = projects.find(p => String(p.id) === String(id));
    return !proj?.parent_id;
  });
  const projectNames = (topLevelIds.length > 0 ? topLevelIds : selectedIds).map(id => {
    const proj = projects.find(p => String(p.id) === String(id));
    return proj?.name || proj?.intent || `Project ${id}`;
  }).join(', ');
  
  // Calculate date range for the timeline
  let minDate = new Date();
  let maxDate = new Date();
  tasks.forEach(task => {
    if (task.start instanceof Date) {
      if (task.start < minDate) minDate = new Date(task.start);
      if (task.start > maxDate) maxDate = new Date(task.start);
    }
    if (task.end instanceof Date) {
      if (task.end < minDate) minDate = new Date(task.end);
      if (task.end > maxDate) maxDate = new Date(task.end);
    }
  });
  
  // Add padding to date range
  minDate.setDate(minDate.getDate() - 2);
  maxDate.setDate(maxDate.getDate() + 2);
  const totalDays = Math.max(1, Math.ceil((maxDate.getTime() - minDate.getTime()) / (1000 * 60 * 60 * 24)));
  
  // Today line for timeline cells
  const todayLineHtml = renderPrintTodayLine(minDate, totalDays);
  
  // Build task list table rows with visual timeline bars (using inline styles for print compatibility)
  const taskRows = tasks.map(task => {
    const mapped = task as GanttMappedTask;
    const startDate = task.start instanceof Date ? formatDateShort(task.start) : '—';
    const endDate = task.end instanceof Date ? formatDateShort(task.end) : '—';
    const progress = typeof task.progress === 'number' ? Math.round(task.progress * 100) : 0;
    const slack = typeof mapped.slack === 'number' ? `${mapped.slack}d` : '—';
    const critical = mapped.isCritical ? '●' : '';
  
    // Calculate bar position and width for timeline visualization
    let barLeft = 0;
    let barWidth = 0;
    if (task.start instanceof Date && task.end instanceof Date) {
      const startOffset = (task.start.getTime() - minDate.getTime()) / (1000 * 60 * 60 * 24);
      const duration = Math.max(1, (task.end.getTime() - task.start.getTime()) / (1000 * 60 * 60 * 24));
      barLeft = (startOffset / totalDays) * 100;
      barWidth = Math.max((duration / totalDays) * 100, 1);
    }
  
    // Use fully inline styles for maximum print compatibility
    return `<tr>
      <td>${esc(task.text || '—')}</td>
      <td style="text-align:center">${startDate}</td>
      <td style="text-align:center">${endDate}</td>
      <td style="text-align:center">${progress}%</td>
      <td style="text-align:center">${slack}</td>
      <td style="text-align:center;color:${mapped.isCritical ? '#dc2626' : '#9ca3af'}">${critical}</td>
      <td style="padding:2px 4px;min-width:300px;-webkit-print-color-adjust:exact;print-color-adjust:exact;color-adjust:exact;">
        <div style="position:relative;height:22px;background:#e5e7eb;border-radius:2px;-webkit-print-color-adjust:exact;print-color-adjust:exact;color-adjust:exact;">
          ${todayLineHtml}
          ${renderPrintBar(mapped, barLeft, barWidth, 22)}
        </div>
      </td>
    </tr>`;
  }).join('');
  
  // Generate week labels for timeline header
  const weekPositions: { label: string; left: number; isMonth: boolean }[] = [];
  const tempDate = new Date(minDate);
  while (tempDate <= maxDate) {
    const dayOffset = (tempDate.getTime() - minDate.getTime()) / (1000 * 60 * 60 * 24);
    const leftPos = (dayOffset / totalDays) * 100;
    const isMonthStart = tempDate.getDate() <= 7 && weekPositions.length > 0;
    weekPositions.push({
      label: formatDt(tempDate, 'date'),
      left: leftPos,
      isMonth: isMonthStart,
    });
    tempDate.setDate(tempDate.getDate() + 7);
  }
  
  const timelineHeader = weekPositions.map(m =>
    `<span style="position:absolute;left:${m.left}%;font-size:0.58em;color:${m.isMonth ? '#111827' : '#6b7280'};font-weight:${m.isMonth ? '700' : '400'};white-space:nowrap;">${m.label}</span>`
  ).join('');
  
  return `
    <!DOCTYPE html>
    <html>
      <head>
        <title>Gantt Chart - ${esc(projectNames)}</title>
        <style>
          * { 
            box-sizing: border-box;
            -webkit-print-color-adjust: exact !important;
            print-color-adjust: exact !important;
            color-adjust: exact !important;
          }
          body { 
            margin: 0; 
            padding: 20px; 
            background: white;
            font-family: system-ui, -apple-system, sans-serif;
            font-size: 11px;
          }
          .print-header {
            margin-bottom: 15px;
            padding-bottom: 10px;
            border-bottom: 2px solid #e5e7eb;
          }
          .print-header h1 {
            margin: 0 0 4px 0;
            font-size: 16px;
            font-weight: 600;
            color: #111827;
          }
          .print-header p {
            margin: 0;
            font-size: 10px;
            color: #6b7280;
          }
  
          /* Task List Section */
          .task-list-section {
            margin-bottom: 20px;
          }
          .task-list-section h2 {
            font-size: 14px;
            font-weight: 600;
            margin: 0 0 10px 0;
            color: #374151;
          }
          .task-table {
            width: 100%;
            border-collapse: collapse;
            font-size: 9px;
          }
          .task-table th {
            background: #f3f4f6;
            border: 1px solid #d1d5db;
            padding: 4px 6px;
            text-align: left;
            font-weight: 600;
            color: #374151;
            white-space: nowrap;
          }
          .task-table td {
            border: 1px solid #e5e7eb;
            padding: 3px 6px;
            color: #4b5563;
          }
          .task-table tr:nth-child(even) {
            background: #f9fafb;
          }
  
          /* Timeline visualization */
          .timeline-header {
            position: relative;
            height: 16px;
            background: #f9fafb;
            border-bottom: 1px solid #e5e7eb;
          }
          .timeline-cell {
            padding: 2px 4px !important;
            min-width: 300px;
          }
          .timeline-bar-container {
            position: relative;
            height: 14px;
            background: #e5e7eb;
            border-radius: 2px;
            -webkit-print-color-adjust: exact !important;
            print-color-adjust: exact !important;
            color-adjust: exact !important;
          }
          .timeline-bar {
            position: absolute;
            height: 100%;
            border-radius: 2px;
            min-width: 4px;
            -webkit-print-color-adjust: exact !important;
            print-color-adjust: exact !important;
            color-adjust: exact !important;
          }
          .timeline-progress {
            height: 100%;
            background: rgba(0,0,0,0.25);
            border-radius: 2px 0 0 2px;
            -webkit-print-color-adjust: exact !important;
            print-color-adjust: exact !important;
            color-adjust: exact !important;
          }
  
          @media print {
            @page { 
              size: landscape; 
              margin: 0.3in; 
            }
            * {
              -webkit-print-color-adjust: exact !important;
              print-color-adjust: exact !important;
              color-adjust: exact !important;
            }
            body { padding: 0; font-size: 8px; }
            .print-header { margin-bottom: 8px; }
            .task-table { font-size: 7px; }
            .task-table th, .task-table td { padding: 2px 4px; }
            .timeline-cell { min-width: 250px; }
            .timeline-bar-container {
              background: #e5e7eb !important;
            }
            .timeline-bar {
              background-color: inherit !important;
            }
          }
        </style>
      </head>
      <body>
        <div class="print-header">
          <h1>Project Gantt Chart</h1>
          <p>${esc(projectNames)} | Generated: ${formatDt(new Date(), 'datetime')} | ${tasks.length} tasks</p>
          ${renderPrintProjectLegend(selectedIds, projects)}
        </div>
  
        <!-- Task List with Timeline -->
        <div class="task-list-section">
          <table class="task-table">
            <thead>
              <tr>
                <th style="width:22%">action.en</th>
                <th style="width:8%;text-align:center">dt_start</th>
                <th style="width:8%;text-align:center">dt_deadline</th>
                <th style="width:6%;text-align:center">percent_complete</th>
                <th style="width:6%;text-align:center">slack</th>
                <th style="width:5%;text-align:center">isCritical</th>
                <th style="width:45%">
                  <div style="position:relative;height:16px;background:#f9fafb;border-bottom:1px solid #e5e7eb;-webkit-print-color-adjust:exact;print-color-adjust:exact;color-adjust:exact;">${timelineHeader}</div>
                </th>
              </tr>
            </thead>
            <tbody>
              ${taskRows}
            </tbody>
          </table>
        </div>
      </body>
    </html>
  `;
}

/** The bars alone, grouped by week; task text overruns its bar. */
export function ganttBarsPage(tasks: GanttTask[], projects: ProjectOption[], selectedIds: string[]): string {
  const topLevelIds = selectedIds.filter(id => {
    const proj = projects.find(p => String(p.id) === String(id));
    return !proj?.parent_id;
  });
  const projectNames = (topLevelIds.length > 0 ? topLevelIds : selectedIds).map(id => {
    const proj = projects.find(p => String(p.id) === String(id));
    return proj?.name || proj?.intent || `Project ${id}`;
  }).join(', ');
  
  // Calculate date range
  let minDate = new Date();
  let maxDate = new Date();
  tasks.forEach(task => {
    if (task.start instanceof Date) {
      if (task.start < minDate) minDate = new Date(task.start);
      if (task.start > maxDate) maxDate = new Date(task.start);
    }
    if (task.end instanceof Date) {
      if (task.end < minDate) minDate = new Date(task.end);
      if (task.end > maxDate) maxDate = new Date(task.end);
    }
  });
  minDate.setDate(minDate.getDate() - 2);
  maxDate.setDate(maxDate.getDate() + 2);
  const totalDays = Math.max(1, Math.ceil((maxDate.getTime() - minDate.getTime()) / (1000 * 60 * 60 * 24)));
  
  // Build bar rows grouped by week
  const getWeekKey = (d: Date) => {
    const mon = new Date(d);
    mon.setDate(mon.getDate() - ((mon.getDay() + 6) % 7)); // Monday
    return mon.toISOString().slice(0, 10);
  };
  const getWeekLabel = (d: Date) => {
    const mon = new Date(d);
    mon.setDate(mon.getDate() - ((mon.getDay() + 6) % 7));
    const sun = new Date(mon);
    sun.setDate(sun.getDate() + 6);
    return `${formatDt(mon, 'date')} – ${formatDt(sun, 'date')}`;
  };
  
  // Group tasks by start week
  const weekGroups = new Map<string, { label: string; rows: string[] }>();
  tasks.forEach(task => {
    const mapped = task as GanttMappedTask;
    let barLeft = 0;
    let barWidth = 0;
    if (task.start instanceof Date && task.end instanceof Date) {
      const startOffset = (task.start.getTime() - minDate.getTime()) / (1000 * 60 * 60 * 24);
      const duration = Math.max(1, (task.end.getTime() - task.start.getTime()) / (1000 * 60 * 60 * 24));
      barLeft = (startOffset / totalDays) * 100;
      barWidth = Math.max((duration / totalDays) * 100, 1);
    }
    const weekKey = task.start instanceof Date ? getWeekKey(task.start) : '9999';
    const weekLabel = task.start instanceof Date ? getWeekLabel(task.start) : 'Unscheduled';
    if (!weekGroups.has(weekKey)) {
      weekGroups.set(weekKey, { label: weekLabel, rows: [] });
    }
    weekGroups.get(weekKey)!.rows.push(
      `<div style="position:relative;height:24px;margin-bottom:2px;">${renderPrintBar(mapped, barLeft, barWidth, 24)}</div>`
    );
  });
  
  // Render grouped with week dividers
  const barRows = Array.from(weekGroups.entries())
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([, group]) =>
      `<div style="margin-top:8px;margin-bottom:4px;border-top:1px solid #d1d5db;padding-top:4px;">
        <div style="font-size:0.67em;font-weight:600;color:#6b7280;margin-bottom:2px;">${group.label}</div>
        ${group.rows.join('')}
      </div>`
    ).join('');
  
  // Week labels for timeline header
  const weekPositions: { label: string; left: number; isMonth: boolean }[] = [];
  const tempDate = new Date(minDate);
  while (tempDate <= maxDate) {
    const dayOffset = (tempDate.getTime() - minDate.getTime()) / (1000 * 60 * 60 * 24);
    const leftPos = (dayOffset / totalDays) * 100;
    const isMonthStart = tempDate.getDate() <= 7 && weekPositions.length > 0;
    weekPositions.push({
      label: formatDt(tempDate, 'date'),
      left: leftPos,
      isMonth: isMonthStart,
    });
    tempDate.setDate(tempDate.getDate() + 7);
  }
  const timelineHeader = weekPositions.map(m =>
    `<span style="position:absolute;left:${m.left}%;font-size:0.67em;color:${m.isMonth ? '#111827' : '#6b7280'};font-weight:${m.isMonth ? '700' : '400'};white-space:nowrap;">${m.label}</span>`
  ).join('');
  
  // Week grid lines
  const gridLines: string[] = [];
  const gridDate = new Date(minDate);
  while (gridDate <= maxDate) {
    const dayOffset = (gridDate.getTime() - minDate.getTime()) / (1000 * 60 * 60 * 24);
    const leftPos = (dayOffset / totalDays) * 100;
    gridLines.push(`<div style="position:absolute;left:${leftPos}%;top:0;bottom:0;width:1px;background:#e5e7eb;-webkit-print-color-adjust:exact;print-color-adjust:exact;"></div>`);
    gridDate.setDate(gridDate.getDate() + 7);
  }
  
  return `
    <!DOCTYPE html>
    <html>
      <head>
        <title>Gantt Chart - ${esc(projectNames)}</title>
        <style>
          * {
            box-sizing: border-box;
            -webkit-print-color-adjust: exact !important;
            print-color-adjust: exact !important;
            color-adjust: exact !important;
          }
          body {
            margin: 0;
            padding: 20px;
            background: white;
            font-family: system-ui, -apple-system, sans-serif;
            font-size: 11px;
          }
          .print-header {
            margin-bottom: 15px;
            padding-bottom: 10px;
            border-bottom: 2px solid #e5e7eb;
          }
          .print-header h1 {
            margin: 0 0 4px 0;
            font-size: 16px;
            font-weight: 600;
            color: #111827;
          }
          .print-header p {
            margin: 0;
            font-size: 10px;
            color: #6b7280;
          }
          @media print {
            @page { size: landscape; margin: 0.3in; }
            * {
              -webkit-print-color-adjust: exact !important;
              print-color-adjust: exact !important;
              color-adjust: exact !important;
            }
            body { padding: 0; }
            .print-header { margin-bottom: 8px; }
          }
        </style>
      </head>
      <body>
        <div class="print-header">
          <h1>Project Gantt Chart</h1>
          <p>${esc(projectNames)} | Generated: ${formatDt(new Date(), 'datetime')} | ${tasks.length} tasks</p>
          ${renderPrintProjectLegend(selectedIds, projects)}
        </div>
  
        <!-- Timeline header -->
        <div style="position:relative;height:20px;border-bottom:2px solid #d1d5db;margin-bottom:4px;">
          ${timelineHeader}
        </div>
  
        <!-- Bar chart -->
        <div style="position:relative;">
          ${renderPrintTodayLine(minDate, totalDays)}
          ${gridLines.join('')}
          ${barRows}
        </div>
      </body>
    </html>
  `;
}
