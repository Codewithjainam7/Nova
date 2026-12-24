import React, { useRef, useEffect } from 'react';
import ReactMarkdown from 'react-markdown';
import { Prism as SyntaxHighlighter } from 'react-syntax-highlighter';
import { vscDarkPlus } from 'react-syntax-highlighter/dist/esm/styles/prism';
import { useNovaStore } from '../../store/useNovaStore';
import clsx from 'clsx';
import { User } from 'lucide-react';

const AGENT_AVATARS: Record<string, { label: string; src: string; ring: string }> = {
  ada: { label: 'ADA', src: './agents/ada.jpg', ring: 'ring-rose-500/50' },
  leon: { label: 'LEON', src: './agents/leon.jpg', ring: 'ring-sky-400/50' },
  wesker: { label: 'WESKER', src: './agents/wesker.jpg', ring: 'ring-emerald-400/50' },
  dimitrescu: { label: 'DIMITRESCU', src: './agents/dimitrescu.jpg', ring: 'ring-amber-400/50' },
  doom: { label: 'DOOM', src: './agents/doom.jpg', ring: 'ring-lime-400/50' },
  jarvis: { label: 'J.A.R.V.I.S.', src: './agents/jarvis.jpg', ring: 'ring-cyan-400/50' },
  arya: { label: 'ARYA', src: './agents/arya.jpg', ring: 'ring-violet-400/50' },
};

function detectSpeaker(content: string): { label: string; src: string; ring: string } {
  const c = content || '';
  if (/\[WESKER\]/i.test(c)) return AGENT_AVATARS.wesker;
  if (/\[LEON\]/i.test(c)) return AGENT_AVATARS.leon;
  if (/\[DIMITRESCU\]/i.test(c)) return AGENT_AVATARS.dimitrescu;
  if (/\[DOOM\]/i.test(c)) return AGENT_AVATARS.doom;
  if (/\[J\.?A\.?R\.?V\.?I\.?S\.?\]/i.test(c)) return AGENT_AVATARS.jarvis;
  if (/\[ARYA\]/i.test(c)) return AGENT_AVATARS.arya;
  return AGENT_AVATARS.ada;
}

export const MessageList: React.FC = () => {
  const { messages, isStreaming } = useNovaStore();
  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    // Use 'auto' instead of 'smooth' to prevent jittery bouncing during fast token streaming
    bottomRef.current?.scrollIntoView({ behavior: 'auto' });
  }, [messages, isStreaming]);

  if (messages.length === 0) {
    return (
      <div className="flex-1 flex flex-col items-center justify-center text-white/50 min-h-0">
        <img
          src="./agents/ada.jpg"
          alt="ADA"
          draggable={false}
          className="w-20 h-20 mb-4 rounded-2xl object-cover object-top ring-2 ring-rose-500/45 shadow-2xl"
        />
        <h2 className="text-2xl font-semibold text-white/85">How can I help you today?</h2>
        <p className="mt-2 text-sm">ADA Autonomous Agent is ready.</p>
      </div>
    );
  }

  return (
    <div className="flex-1 overflow-y-auto w-full scroll-smooth flex flex-col min-h-0">
      <div className="flex flex-col flex-1 max-w-3xl w-full mx-auto px-4 py-6">
        {/* Flexible spacer that pushes content to bottom when there are few messages */}
        <div className="flex-1" />

        <div className="flex flex-col space-y-6 w-full pt-8">
          {messages.map((msg, index) => {
            const speaker = msg.role === 'user' ? null : detectSpeaker(msg.content);
            return (
            <div key={msg.id} className={clsx("flex gap-4 w-full", msg.role === 'user' ? "flex-row-reverse" : "flex-row")}>
              {msg.role === 'user' ? (
                <div className="flex-shrink-0 w-9 h-9 rounded-full flex items-center justify-center bg-white/10 mt-1">
                  <User className="w-5 h-5 text-white/80" />
                </div>
              ) : (
                <img
                  src={speaker!.src}
                  alt={speaker!.label}
                  draggable={false}
                  className={clsx(
                    "flex-shrink-0 w-9 h-9 rounded-xl object-cover object-top mt-1 ring-1",
                    speaker!.ring
                  )}
                />
              )}
              <div className={clsx("flex flex-col gap-1 max-w-[85%]", msg.role === 'user' ? "items-end" : "items-start")}>
                <span className="text-xs text-white/45 font-medium px-1">
                  {msg.role === 'user' ? 'You' : speaker!.label}
                </span>
                <div className={clsx(
                  "px-5 py-3 rounded-2xl text-[15px] leading-relaxed shadow-sm",
                  msg.role === 'user'
                    ? "bg-blue-600 text-white rounded-tr-sm"
                    : "bg-[#1e1f26] text-white/90 rounded-tl-sm"
                )}>
                  {msg.role === 'user' ? (
                    <div className="whitespace-pre-wrap">{msg.content}</div>
                  ) : (
                    <ReactMarkdown
                      components={{
                        code({node: _node, inline, className, children, ...props}: any) {
                          const match = /language-(\w+)/.exec(className || '')
                          return !inline && match ? (
                            <SyntaxHighlighter
                              {...props}
                              style={vscDarkPlus}
                              language={match[1]}
                              PreTag="div"
                              className="rounded-xl my-4 text-xs"
                            >
                              {String(children).replace(/\n$/, '')}
                            </SyntaxHighlighter>
                          ) : (
                            <code {...props} className="bg-black/30 px-1.5 py-0.5 rounded text-pink-300">
                              {children}
                            </code>
                          )
                        }
                      }}
                    >
                      {msg.content}
                    </ReactMarkdown>
                  )}
                  {isStreaming && index === messages.length - 1 && msg.role === 'assistant' && (
                    <span className="inline-block w-2 h-4 ml-1 bg-white animate-pulse align-middle" />
                  )}
                </div>
              </div>
            </div>
            );
          })}
          <div ref={bottomRef} className="h-4" />
        </div>
      </div>
    </div>
  );
};
