import defaultMdxComponents from 'fumadocs-ui/mdx';
import { Step, Steps } from 'fumadocs-ui/components/steps';
import { Tab, Tabs } from 'fumadocs-ui/components/tabs';
import type { MDXComponents } from 'mdx/types';
import {
  AssetTemplates,
  CommitReveal,
  DataPipeline,
  Mechanisms,
  RoundTimeline,
  ScoreScale,
  SystemDiagram,
} from '@site/components/diagrams';
import { Timeline } from '@site/components/diagrams/timeline';

export function getMDXComponents(components?: MDXComponents) {
  return {
    ...defaultMdxComponents,
    Step,
    Steps,
    Tab,
    Tabs,
    AssetTemplates,
    CommitReveal,
    DataPipeline,
    Mechanisms,
    RoundTimeline,
    ScoreScale,
    SystemDiagram,
    Timeline,
    ...components,
  } satisfies MDXComponents;
}

export const useMDXComponents = getMDXComponents;

declare global {
  type MDXProvidedComponents = ReturnType<typeof getMDXComponents>;
}
