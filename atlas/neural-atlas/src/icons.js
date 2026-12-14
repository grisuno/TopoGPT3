import {
  Box,
  Layers,
  Crosshair,
  ChartNoAxesColumn,
  BookOpen,
  Info,
  Maximize,
  Minimize,
  Plus,
  Minus,
  Scan,
  ScanSearch,
  Mouse,
  MousePointer2,
  RotateCcw,
  ChevronRight,
  ChevronLeft,
  ChevronDown,
  ArrowRight,
  ArrowUpRight,
  ArrowLeft,
  StepBack,
  StepForward,
  Play,
  Pause,
  X,
  Gauge,
  Settings,
  Check,
  Orbit,
  Activity,
  AudioLines,
  Braces,
  PanelRightClose,
  PanelRightOpen,
  Grid3x3,
  Grid2x2,
  Hash,
  Download,
  FileText,
  ExternalLink,
  Waypoints,
  Lightbulb,
  Maximize2,
  Type,
  TextQuote,
  Workflow,
  MemoryStick,
  RefreshCw,
} from 'lucide'
const icons = {
  Box,
  Layers,
  Crosshair,
  ChartNoAxesColumn,
  BookOpen,
  Info,
  Maximize,
  Minimize,
  Plus,
  Minus,
  Scan,
  ScanSearch,
  Mouse,
  MousePointer2,
  RotateCcw,
  ChevronRight,
  ChevronLeft,
  ChevronDown,
  ArrowRight,
  ArrowUpRight,
  ArrowLeft,
  StepBack,
  StepForward,
  Play,
  Pause,
  X,
  Gauge,
  Settings,
  Check,
  Orbit,
  Activity,
  AudioLines,
  Braces,
  PanelRightClose,
  PanelRightOpen,
  Grid3x3,
  Grid2x2,
  Hash,
  Download,
  FileText,
  ExternalLink,
  Waypoints,
  Lightbulb,
  Maximize2,
  Type,
  TextQuote,
  Workflow,
  MemoryStick,
  RefreshCw,
}
export function icon(name, size = 18, weight = 1.7) {
  const paths = icons[name]
    .map(
      ([tag, props]) =>
        '<' +
        tag +
        ' ' +
        Object.entries(props)
          .map(([k, v]) => k + '="' + v + '"')
          .join(' ') +
        '/>',
    )
    .join('')
  return `<svg aria-hidden="true" class="icon ${name}" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${weight}" stroke-linecap="round" stroke-linejoin="round">${paths}</svg>`
}
export function fillIcons(root = document) {
  root.querySelectorAll('[data-icon]').forEach(el => {
    const [name, size] = el.dataset.icon.split(' ')
    el.outerHTML = icon(name, size)
  })
}
