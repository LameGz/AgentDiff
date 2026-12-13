'use client'

// TipTap 富文本输入(codeg 同款栈): Enter 发送 / Shift+Enter 换行,
// 内置圆形发送按钮(与 Enter 同一条路径), 纯文本取值(editor.getText)。
import { useEffect } from 'react'
import { useEditor, EditorContent } from '@tiptap/react'
import StarterKit from '@tiptap/starter-kit'
import Placeholder from '@tiptap/extension-placeholder'
import { ArrowUp } from 'lucide-react'

export function RichInput(p: {
  placeholder: string
  onSend: (text: string) => void
  disabled?: boolean
  className?: string
}) {
  const editor = useEditor({
    // Next 预渲染(静态导出)下必须关掉立即渲染, 挂载后再建实例
    immediatelyRender: false,
    extensions: [
      StarterKit.configure({ heading: false, blockquote: false, codeBlock: false }),
      Placeholder.configure({ placeholder: p.placeholder }),
    ],
    editorProps: {
      attributes: {
        class: 'rich-input prose-none min-h-[36px] max-h-[160px] overflow-y-auto px-1 py-1.5 text-[13px] outline-none',
      },
      handleKeyDown: (_view, event) => {
        if (event.key === 'Enter' && !event.shiftKey) {
          event.preventDefault()
          const text = (editor?.getText() ?? '').trim()
          if (text) {
            p.onSend(text)
            editor?.commands.clearContent(true)
            editor?.commands.focus()
          }
          return true
        }
        return false
      },
    },
  })
  useEffect(() => {
    if (editor) editor.setEditable(!p.disabled)
  }, [p.disabled, editor])
  return (
    <div className={`flex min-w-0 flex-1 items-end gap-2 ${p.className ?? ''}`}>
      <EditorContent editor={editor} className="min-w-0 flex-1" />
      <button title="发送" type="button"
        onClick={() => {
          const text = (editor?.getText() ?? '').trim()
          if (!text) return
          p.onSend(text)
          editor?.commands.clearContent(true)
          editor?.commands.focus()
        }}
        className="flex size-8 shrink-0 items-center justify-center rounded-full bg-primary text-primary-foreground transition-transform hover:scale-105 active:scale-95 disabled:opacity-40"
        disabled={p.disabled}>
        <ArrowUp className="size-4" />
      </button>
    </div>
  )
}
