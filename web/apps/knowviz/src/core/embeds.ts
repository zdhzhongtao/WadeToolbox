import manifest from '../../embeds.manifest.json'
import type { ResolvedEmbed } from './types'

interface EmbedManifestShape {
  version: number
  embeds: ResolvedEmbed[]
}

const EMBED_LIST = (manifest as EmbedManifestShape).embeds

export function getEmbed(id: string | undefined): ResolvedEmbed | undefined {
  if (!id) return undefined
  return EMBED_LIST.find((e) => e.id === id)
}

/** 把 public 下的相对路径解析为当前站点基址下的绝对 URL（支持任意子路径托管） */
export function publicUrl(relativePath: string): string {
  return new URL(relativePath.replace(/^\.?\//, ''), document.baseURI).toString()
}
