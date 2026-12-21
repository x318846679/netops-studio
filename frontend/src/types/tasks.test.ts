import assert from 'node:assert/strict'
import test from 'node:test'
import { joinTaskDescriptions, splitTaskDescriptions } from './tasks.ts'

test('拆分旧描述与多段描述', () => {
  assert.deepEqual(splitTaskDescriptions(null), [])
  assert.deepEqual(splitTaskDescriptions('  旧描述  '), ['旧描述'])
  assert.deepEqual(splitTaskDescriptions('第一段\n\n第二段'), ['第一段', '第二段'])
  assert.deepEqual(splitTaskDescriptions('段内换行\n保留\n\n下一段'), ['段内换行\n保留', '下一段'])
})

test('合并多段描述', () => {
  assert.equal(joinTaskDescriptions(['', '第一段', ' 第二段 ']), '第一段\n\n第二段')
  assert.equal(joinTaskDescriptions(['', '   ']), null)
})

test('保存后拆分可还原段落', () => {
  const parts = ['背景说明', '处理方案\n第二步', '验收标准']
  assert.deepEqual(splitTaskDescriptions(joinTaskDescriptions(parts)), parts)
})
