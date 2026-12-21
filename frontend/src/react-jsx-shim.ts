import React from 'react'
import type { ElementType, Key } from 'react'

export const Fragment = React.Fragment

function createElement(type: ElementType, props: Record<string, unknown> | null, key?: Key | null) {
  if (props == null) {
    return React.createElement(type, key == null ? null : { key })
  }
  return React.createElement(type, key == null ? props : { ...props, key })
}

export const jsx = createElement
export const jsxs = createElement

export function jsxDEV(
  type: ElementType,
  props: Record<string, unknown> | null,
  key?: Key | null,
  _isStaticChildren?: boolean,
  _source?: unknown,
  _self?: unknown,
) {
  return createElement(type, props, key)
}
